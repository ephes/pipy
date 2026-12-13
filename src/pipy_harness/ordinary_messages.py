"""Extension messages on the ordinary durable routes (DE44zf).

An ordinary extension queues messages in two outboxes: ``send_user_message``
(a prompt) and ``send_message`` (a custom message, routed by its
``deliverAs`` and ``triggerTurn`` options). The durable routes take them
where the extensions' code ran (after a command, the ``input`` hooks, the
``before_agent_start`` hooks, the ``mcp_servers_change`` handlers):

* A custom message with ``deliverAs: "nextTurn"`` waits on the route
  (:class:`NextTurnMessages`) for the next prompt that starts a run, as Pi's
  ``sendCustomMessage`` keeps it in ``_pendingNextTurnMessages`` until
  ``_startRun``. That prompt's admission places it after the prompt's entry,
  in the same commit, as a ``pipy.custom-message`` record
  (``native/durable/custom_messages.py``), so every request of the run and of
  every later run carries it as user context, a recovered request too, and a
  committed one is never placed again. One not committed when the process
  ends (it waits in memory, as in the ordinary session) is dropped with it.
* A displayed one is shown when it is taken: as the ordinary headless and
  line-mode session shows it (``<customType>:`` and its message renderer's
  lines on the notice line), or, in the terminal's editor, drawn with its
  message renderer when its record commits (``notice`` off).
* Every other message (a prompt, a steer, a follow-up, a ``triggerTurn``
  message, one with no routing) is still dropped with one notice
  (``…: N queued message(s) dropped``): the order of the ordinary queue
  between a prompt and the custom messages the same extension queues is not
  kept by a durable admission yet (DE44zf limits).
"""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, cast

from pipy_harness.native.durable.custom_messages import CustomMessageRecord

if TYPE_CHECKING:
    from pipy_harness.native.extension_types import QueuedCustomMessage
    from pipy_harness.native.extensions.contracts import (
        RegisteredMessageRenderer,
        _ExtensionRuntime,
    )


def next_turn(message: object) -> bool:
    """Whether ``message`` is a custom message the ordinary routing
    (``deliverAs``, also ``deliver_as``) makes next-turn context."""
    from pipy_harness.native.extension_types import QueuedCustomMessage

    if not isinstance(message, QueuedCustomMessage):
        return False
    options = message.options
    deliver_as = options.get("deliverAs")
    if deliver_as is None:
        deliver_as = options.get("deliver_as")
    return deliver_as == "nextTurn"


def record(message: QueuedCustomMessage) -> CustomMessageRecord:
    """The durable record of a queued custom message: its details as the
    ordinary renderer payload keeps them (JSON, bounded)."""
    from pipy_harness.native.extensions.custom_payloads import (
        safe_custom_entry_data,
    )

    return CustomMessageRecord(
        message.custom_type,
        message.content,
        message.display,
        safe_custom_entry_data(message.details),
    )


def rendered_lines(
    renderers: Mapping[str, RegisteredMessageRenderer],
    held: CustomMessageRecord,
    width: int = 80,
) -> tuple[str, ...]:
    """The lines the ordinary session draws for ``held``: its extension's
    message renderer's, else its content (``render_custom_message_entry``)."""
    from pipy_harness.native.extensions.custom_payloads import (
        render_extension_message,
    )

    if held.custom_type not in renderers:
        return tuple(held.content.splitlines() or [""])
    rendered = render_extension_message(
        renderers, held.custom_type, held.payload(), width=width
    )
    return tuple(str(line) for line in rendered.lines)


class NextTurnMessages:
    """The next-turn custom messages a route holds, in the order they were
    sent; shared by the threads that run extension code (RPC runs commands
    concurrently) and the admission that places them."""

    def __init__(
        self, runtime: _ExtensionRuntime, notify: Callable[[str], None]
    ) -> None:
        self._runtime = runtime
        self._notify = notify
        self._lock = threading.Lock()
        # Taking a message from the outbox and holding it is one step, so two
        # threads draining at once keep the order the extension sent.
        self.draining = threading.Lock()
        self._held: list[CustomMessageRecord] = []
        # Show a displayed message on the notice line when it is taken; the
        # editor draws its committed record instead.
        self.notice = True

    def hold(self, held: CustomMessageRecord) -> None:
        with self._lock:
            self._held.append(held)

    def show(self, held: CustomMessageRecord) -> None:
        """The ordinary headless notice of a displayed ``held`` (sanitized
        as ``emit_diagnostic`` prints it)."""
        from pipy_harness.native.session_tree_commands import sanitize_label_text

        if not (held.display and self.notice):
            return
        lines = rendered_lines(self._runtime.message_renderers, held)
        text = "\n".join(
            (f"{held.custom_type}:", *lines) if lines else (held.custom_type,)
        )
        self._notify("\n".join(sanitize_label_text(line) for line in text.splitlines()))

    def peek(self) -> tuple[CustomMessageRecord, ...]:
        with self._lock:
            return tuple(self._held)

    def clear(self) -> None:
        """Forget every held message: another session replaces this one
        (the ordinary transition clears its queued next-turn context)."""
        with self._lock:
            self._held.clear()

    def taken(self, records: tuple[CustomMessageRecord, ...]) -> None:
        """Forget ``records``, the held ones a commit placed (more may have
        been held, or the list cleared by a transition, since); the commit
        stands, so a record already gone is no error."""
        with self._lock:
            for record in records:
                for index, held in enumerate(self._held):
                    if held is record:
                        del self._held[index]
                        break


def durable(held: CustomMessageRecord) -> bool:
    """Whether a store accepts ``held``'s details (finite binary64 numbers;
    the ordinary payload keeps any JSON integer)."""
    from pipy_harness.native.durable.codec import JsonValueError, OwnedJson

    try:
        OwnedJson(held.details)
    except JsonValueError:
        return False
    return True


def _drain(
    runtime: _ExtensionRuntime, held: NextTurnMessages | None
) -> tuple[list[object], list[CustomMessageRecord], int]:
    """Take the custom outbox in order: hold each next-turn message a store
    accepts; return everything taken (released by the caller), what was
    held and how many no store accepts."""
    taken: list[object] = []
    while True:
        try:
            taken.append(runtime.custom_outbox.pop(0))
        except IndexError:
            break
    kept: list[CustomMessageRecord] = []
    unstorable = 0
    for message in taken:
        if held is None or not next_turn(message):
            continue
        converted = record(cast("QueuedCustomMessage", message))
        if durable(converted):
            held.hold(converted)
            kept.append(converted)
        else:
            unstorable += 1
    return taken, kept, unstorable


def route_queued(
    runtime: _ExtensionRuntime,
    notify: Callable[[str], None],
    after: str,
    held: NextTurnMessages | None,
) -> None:
    """Take every message waiting in the extensions' outboxes: next-turn
    custom messages wait in ``held``; the rest is dropped with one notice
    (``after`` names the code that ran), a next-turn message whose details
    no store accepts with its own. Everything waiting is taken, not only
    what this command or hook queued: RPC runs commands concurrently and the
    outboxes are shared, so a message cannot be attributed. The prompts are
    taken with one atomic ``pop`` each, without a lock; the custom messages
    under ``held.draining``, and every message taken is released (its
    finalizer is extension code and may wait for another command's drop) and
    shown only after it."""
    dropped = 0
    while True:
        try:
            runtime.outbox.pop(0)
        except IndexError:
            break
        dropped += 1
    with held.draining if held is not None else contextlib.nullcontext():
        taken, kept, unstorable = _drain(runtime, held)
    dropped += len(taken) - len(kept) - unstorable
    del taken
    if held is not None:
        for converted in kept:
            held.show(converted)
    if unstorable:
        notify(
            f"{after}: {unstorable} next-turn message(s) dropped (details "
            "with a number a durable store cannot keep exactly)"
        )
    if dropped:
        notify(
            f"{after}: {dropped} queued message(s) dropped (a durable "
            "session does not deliver them)"
        )


__all__ = [
    "NextTurnMessages",
    "durable",
    "next_turn",
    "record",
    "rendered_lines",
    "route_queued",
]
