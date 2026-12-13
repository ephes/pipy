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

import bisect
import json
import threading
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any, cast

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
    concurrently) and the admission that places them.

    A drain takes the outbox under the lock with plain ``pop`` calls and
    numbers what it took; it classifies and converts each message after
    releasing it (that may run extension code) and settles each number. The
    held records stay in number order, and an admission reads only those
    before the first number still unsettled, so a later message never joins
    a run ahead of an earlier one and no thread waits for another's
    extension code."""

    def __init__(
        self, runtime: _ExtensionRuntime, notify: Callable[[str], None]
    ) -> None:
        self._runtime = runtime
        self._notify = notify
        self._lock = threading.Lock()
        self._next = 0
        self._epoch = 0
        self._unsettled: set[int] = set()
        self._held: list[tuple[int, CustomMessageRecord]] = []
        # Show a displayed message on the notice line when it is taken; the
        # editor draws its committed record instead.
        self.notice = True

    def take(self, outbox: list[Any]) -> tuple[int, list[tuple[int, object]]]:
        """Everything waiting in ``outbox``, numbered in order, and the epoch
        to settle it in."""
        taken: list[tuple[int, object]] = []
        with self._lock:
            while outbox:
                taken.append((self._next, outbox.pop(0)))
                self._unsettled.add(self._next)
                self._next += 1
            return self._epoch, taken

    def settle(self, epoch: int, number: int, held: CustomMessageRecord | None) -> None:
        """End message ``number``: hold ``held`` at its place, unless a
        transition cleared the epoch it was taken in."""
        with self._lock:
            self._unsettled.discard(number)
            if held is None or epoch != self._epoch:
                return
            bisect.insort(self._held, (number, held), key=lambda item: item[0])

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
        """The held records before the first message still being settled."""
        with self._lock:
            limit = min(self._unsettled, default=self._next)
            return tuple(held for number, held in self._held if number < limit)

    def clear(self) -> None:
        """Forget every held message: another session replaces this one
        (the ordinary transition clears its queued next-turn context)."""
        with self._lock:
            self._held.clear()
            self._unsettled.clear()
            self._epoch += 1

    def taken(self, records: tuple[CustomMessageRecord, ...]) -> None:
        """Forget ``records``, the held ones a commit placed (more may have
        been held, or the list cleared by a transition, since); the commit
        stands, so a record already gone is no error."""
        with self._lock:
            placed = {id(record) for record in records}
            self._held = [item for item in self._held if id(item[1]) not in placed]


def durable(held: CustomMessageRecord) -> bool:
    """Whether a store accepts ``held``'s record as it is and every writer
    can write it: plain strings, ``OwnedJson`` of its entry (every number a
    finite binary64 value, no two keys alike in UTF-16), UTF-8 text."""
    from pipy_harness.native.durable.codec import OwnedJson
    from pipy_harness.native.durable.custom_messages import custom_message_entry

    # Plain strings first: building the entry then runs no extension code.
    if type(held.custom_type) is not str or type(held.content) is not str:
        return False
    try:
        OwnedJson(custom_message_entry(held))
        # Every writer encodes it as UTF-8 (no unpaired surrogate).
        json.dumps(held.payload(), ensure_ascii=False).encode("utf-8")
    except ValueError:
        return False
    return True


def _outcome(message: object) -> CustomMessageRecord | str:
    """``message``'s record to hold, else why it is dropped: ``"unstorable"``
    (no store keeps it exactly) or ``"dropped"`` (no next-turn context, or
    its extension's values raise anything but an interrupt or an exit)."""
    try:
        if not next_turn(message):
            return "dropped"
        converted = record(cast("QueuedCustomMessage", message))
        return converted if durable(converted) else "unstorable"
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException:  # noqa: BLE001 - an extension's value drops its own message only
        return "dropped"


def _settle_all(
    held: NextTurnMessages, outbox: list[Any]
) -> tuple[list[CustomMessageRecord], int, int]:
    """Take ``outbox`` and settle each message on its own: the records held,
    how many no store accepts, how many else are dropped. Returns no
    message, so each is released with this frame."""
    epoch, taken = held.take(outbox)
    kept: list[CustomMessageRecord] = []
    unstorable = dropped = 0
    try:
        for number, message in taken:
            outcome = _outcome(message)
            if isinstance(outcome, CustomMessageRecord):
                held.settle(epoch, number, outcome)
                kept.append(outcome)
                continue
            held.settle(epoch, number, None)
            if outcome == "unstorable":
                unstorable += 1
            else:
                dropped += 1
    finally:
        # An interrupt ending this drain early drops the rest, never blocks it.
        for number, _message in taken:
            held.settle(epoch, number, None)
    return kept, unstorable, dropped


def route_queued(
    runtime: _ExtensionRuntime,
    notify: Callable[[str], None],
    after: str,
    held: NextTurnMessages | None,
) -> None:
    """Take every message waiting in the extensions' outboxes: next-turn
    custom messages wait in ``held``; the rest is dropped with one notice
    (``after`` names the code that ran), a next-turn message whose details
    no store accepts with its own, one whose values raise as any other.
    Everything waiting is taken, not only what this command or hook queued:
    RPC runs commands concurrently and the outboxes are shared, so a message
    cannot be attributed. A message is released (its finalizer is extension
    code and may wait for another command's drop) and shown only after the
    lock."""
    dropped = 0
    while True:
        try:
            runtime.outbox.pop(0)
        except IndexError:
            break
        dropped += 1
    if held is None:
        while True:
            try:
                runtime.custom_outbox.pop(0)
            except IndexError:
                break
            dropped += 1
    else:
        kept, unstorable, failed = _settle_all(held, runtime.custom_outbox)
        dropped += failed
        for converted in kept:
            held.show(converted)
        if unstorable:
            notify(
                f"{after}: {unstorable} next-turn message(s) dropped (a "
                "durable store cannot keep them exactly)"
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
