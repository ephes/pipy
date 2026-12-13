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
* A steer, a follow-up, a ``triggerTurn`` message taken while no run
  executes (the ordinary ``in_agent_turn``) and every ``send_user_message``
  prompt wait on the route as inputs (DE44zg, :class:`HeldInput`), in the
  order the ordinary queue takes them (``CodingInputQueue.take_next``: the
  retained handoffs, then steers, then follow-ups, then prompts, each in the
  order sent; the ordinary drain delivers the prompts before the custom
  messages). The route admits them (``admit_held_inputs``) after the code
  that sent them and after each run, each as a run of its own once the
  conversation is idle, as the ordinary loop takes each one as an accepted
  input of its own (DE44zi): its ``input`` hooks and references once
  (``prepared``; the stored text stays the one sent, the hooks' text and
  excerpts are its run's provider text), the ``before_agent_start`` hooks
  of its run, the next-turn messages waiting. When such a run starts, the
  first steer or follow-up held before its preparation is retained
  (``retained``), as the ordinary agent loop's end takes one into the
  retained handoffs before the next drain. A custom message is placed as a
  ``pipy.custom-message`` record that is its run's input, a prompt as
  ``pi.user``. One not admitted when the process ends is dropped with it, as
  a held next-turn message.
* A custom message without a routing (or a ``triggerTurn`` one taken while
  a run executes) is dropped with its own notice: the ordinary session
  appends it to the history outside any run, which a durable route does
  not do (DE44zg limits).
"""

from __future__ import annotations

import bisect
import json
import threading
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.durable.custom_messages import (
    CustomEntryRecord,
    CustomMessageRecord,
)

if TYPE_CHECKING:
    from pipy_harness.native.extension_types import (
        QueuedCustomMessage,
        QueuedUserMessage,
    )
    from pipy_harness.native.extensions.contracts import (
        RegisteredMessageRenderer,
        _ExtensionRuntime,
    )


# The order the ordinary queue takes its inputs in (``take_next``).
_PRIORITY = {"steer": 0, "followUp": 1, "prompt": 2}


@dataclass(frozen=True, slots=True, eq=False)
class HeldInput:
    """One input a route holds until it is admitted (DE44zg): its request
    key, its user message, the entry it is placed under (``None``:
    ``pi.user``), its mode, its custom message (``None`` for a prompt) and,
    once its route prepared it, the provider text of its run (the ``input``
    hooks' text with its ``@path`` excerpts; ``None``: the text itself)."""

    key: str
    message: AgentUserMessage
    entry: dict[str, Any] | None
    mode: str
    record: CustomMessageRecord | None = None
    provider_text: str | None = None


# What a route makes of a queued input's text, as the ordinary loop treats a
# taken extension input (``CodingAcceptedInputPreparer``): its ``input`` hooks
# and its references; ``None`` when a hook handled it.
PreparePrompt = Callable[[str], tuple[AgentUserMessage, str | None] | None]


def routing(message: object, executing: bool = False) -> str | None:
    """How the ordinary routing (``_route_legacy_custom_message_input``)
    delivers a custom message: ``"nextTurn"``, ``"steer"``, ``"followUp"``,
    ``"prompt"`` (``triggerTurn`` while no run ``executing``) or ``None``
    (only appended)."""
    from pipy_harness.native.extension_types import QueuedCustomMessage

    if not isinstance(message, QueuedCustomMessage):
        return None
    options = message.options
    deliver_as = options.get("deliverAs")
    if deliver_as is None:
        deliver_as = options.get("deliver_as")
    if deliver_as == "nextTurn":
        return "nextTurn"
    if deliver_as == "steer":
        return "steer"
    if deliver_as in {"followUp", "follow_up"}:
        return "followUp"
    if not executing and (
        options.get("triggerTurn") is True or options.get("trigger_turn") is True
    ):
        return "prompt"
    return None


def next_turn(message: object) -> bool:
    """Whether ``message`` is a custom message the ordinary routing
    (``deliverAs``, also ``deliver_as``) makes next-turn context."""
    return routing(message) == "nextTurn"


def record(
    message: QueuedCustomMessage, input: str | None = None
) -> CustomMessageRecord:
    """The durable record of a queued custom message: its details as the
    ordinary renderer payload keeps them (JSON, bounded); ``input`` the
    run input it is (DE44zg)."""
    from pipy_harness.native.extensions.custom_payloads import (
        safe_custom_entry_data,
    )

    return CustomMessageRecord(
        message.custom_type,
        message.content,
        message.display,
        safe_custom_entry_data(message.details),
        input,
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
    """The next-turn custom messages and the inputs (DE44zg) a route holds,
    in the order they were sent; shared by the threads that run extension
    code (RPC runs commands concurrently) and the admissions that place
    them.

    A drain takes the outboxes under the lock with plain ``pop`` calls and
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
        # A command's ``ctx.append_entry`` records waiting for the idle
        # conversation (DE44zi), in the order appended.
        self._entries: list[CustomEntryRecord] = []
        self._inputs: list[tuple[int, HeldInput]] = []
        # The inputs prepared once (their hooks ran), by request key, with
        # the drain number reached when their preparation began.
        self._prepared: dict[str, tuple[HeldInput | None, int]] = {}
        # The retained handoffs (``retain``), by request key, in order.
        self._retained: dict[str, int] = {}
        self._retains = 0
        # The first drain number of the current session: a mark below it was
        # taken in a session a transition replaced (``intake``).
        self._floor = 0
        # One drain takes the outboxes at a time; a drain that finds one
        # running leaves its messages to it (``take``).
        self._draining = False
        self._again = False
        self._drain_flag = threading.Lock()
        # Whether a run executes (the ordinary ``in_agent_turn``), bound by
        # the product session (DE44zg); none before it opens.
        self._executing: Callable[[], bool] = _idle
        # Show a displayed message on the notice line when it is taken; the
        # editor draws its committed record instead.
        self.notice = True
        # The route's preparation of a queued input; none: as it is.
        self.prepare: PreparePrompt | None = None

    def bind(self, executing: Callable[[], bool]) -> None:
        """Read whether a run executes from ``executing`` from now on."""
        self._executing = executing

    def executing(self) -> bool:
        """Whether a run executes now; a failing read is no run."""
        try:
            return bool(self._executing())
        except Exception:  # noqa: BLE001 - a closing session executes nothing
            return False

    def take(self, *outboxes: list[Any]) -> tuple[int, list[tuple[int, object]]]:
        """Everything waiting in ``outboxes``, one after the other, numbered
        in order as it is popped, and the epoch to settle it in. A drain
        that finds another taking takes nothing and leaves its messages to
        that one, which takes once more: a finalizer the popping runs may
        wait for that drain, and numbering outside the lock could put a
        later prompt ahead of an earlier one."""
        with self._drain_flag:
            if self._draining:
                self._again = True
                return self._epoch, []
            self._draining = True
        taken: list[tuple[int, object]] = []
        try:
            while True:
                with self._lock:
                    epoch = self._epoch
                    for outbox in outboxes:
                        while outbox:
                            taken.append((self._next, outbox.pop(0)))
                            self._unsettled.add(self._next)
                            self._next += 1
                with self._drain_flag:
                    if not self._again:
                        self._draining = False
                        return epoch, taken
                    self._again = False
        except BaseException:
            with self._drain_flag:
                self._draining = self._again = False
            raise

    def settle(
        self,
        epoch: int,
        number: int,
        held: CustomMessageRecord | HeldInput | None,
    ) -> None:
        """End message ``number``: hold ``held`` at its place, unless a
        transition cleared the epoch it was taken in."""
        with self._lock:
            self._unsettled.discard(number)
            if held is None or epoch != self._epoch:
                return
            if isinstance(held, HeldInput):
                bisect.insort(self._inputs, (number, held), key=lambda item: item[0])
            else:
                bisect.insort(self._held, (number, held), key=lambda item: item[0])

    def show(self, held: CustomMessageRecord, *, drawn: bool = True) -> None:
        """The ordinary headless notice of a displayed ``held`` (sanitized
        as ``emit_diagnostic`` prints it); ``drawn``: the editor draws its
        committed record instead (a next-turn record)."""
        from pipy_harness.native.session_tree_commands import sanitize_label_text

        if not held.display or (drawn and not self.notice):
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

    def inputs(self) -> tuple[HeldInput, ...]:
        """The held inputs before the first message still being settled, in
        the order the ordinary queue takes them (DE44zg): the retained
        handoffs first, then one already taken (its preparation began) that
        waits for its admission (DE44zi)."""
        with self._lock:
            limit = min(self._unsettled, default=self._next)
            waiting = [item for item in self._inputs if item[0] < limit]
            retained = dict(self._retained)
            taken = set(self._prepared)

        def order(item: tuple[int, HeldInput]) -> tuple[int, int, int]:
            number, held = item
            if held.key in retained:
                return (0, retained[held.key], 0)
            if held.key in taken:
                return (1, 0, number)
            return (2, _PRIORITY[held.mode], number)

        waiting.sort(key=order)
        return tuple(held for _number, held in waiting)

    def taken_input(self, item: HeldInput) -> None:
        """Forget ``item``, admitted (or refused) by a commit; one a
        transition already cleared is no error."""
        with self._lock:
            self._inputs = [held for held in self._inputs if held[1] is not item]
            self._prepared.pop(item.key, None)
            self._retained.pop(item.key, None)

    def take_outboxes(self) -> None:
        """Take what waits in the outboxes, as the ordinary loop drains
        them before it takes the next input (``select_next_step``): what
        the agent and session event hooks (``session_start``,
        ``agent_end``) queued, which no other drain point took yet. Only
        while no run executes: a message is routed by whether a run
        executes when it is taken (a ``triggerTurn`` one sent before the
        run ended starts a run after it), and an input taken during a run
        starts none."""
        if self.executing():
            return
        # Routed as taken: a run that starts meanwhile does not make them
        # messages sent during a run.
        route_queued(
            self._runtime,
            self._notify,
            "extension event hooks",
            self,
            executing=False,
        )

    def intake(self, mark: int | None = None) -> int:
        """A typed prompt is taken: take the outboxes, as the ordinary loop
        does before it takes an input, and return the drain number reached;
        the prompt carries it, so its run retains only what was held before
        its preparation began (``retain_before``), not what its ``input``
        hooks or a later prompt's queue. ``mark``: the one the prompt
        already carries, kept unless a transition replaced the session it
        was taken in."""
        self.take_outboxes()
        with self._lock:
            if mark is not None and mark >= self._floor:
                return mark
            return self._next

    def retain(self, item: HeldInput) -> None:
        """The run ``item`` starts was admitted: retain as ``retain_before``
        from where ``item``'s preparation began."""
        with self._lock:
            found = self._prepared.get(item.key)
            mark = self._next if found is None else found[1]
        self.retain_before(mark, item)

    def retain_before(self, mark: int, item: HeldInput | None = None) -> None:
        """A run was admitted (``item``'s, else a typed prompt's): retain
        the first steer or follow-up held before ``mark``, as the ordinary
        agent loop's end takes one (``take_next_for_agent_loop``) into the
        retained handoffs before the next drain takes what the run's hooks
        and tools sent (DE44zi). Prompts and handoffs already retained are
        not taken."""
        with self._lock:
            candidates = [
                (number, held)
                for number, held in self._inputs
                if number < mark
                and (item is None or (held is not item and held.key != item.key))
                and held.mode in ("steer", "followUp")
                and held.key not in self._retained
            ]
            if not candidates:
                return
            _number, chosen = min(
                candidates, key=lambda c: (_PRIORITY[c[1].mode], c[0])
            )
            self._retained[chosen.key] = self._retains
            self._retains += 1

    def prepared(self, item: HeldInput) -> HeldInput | None:
        """``item`` as the ordinary loop prepares a taken extension input
        (``prepare``: its ``input`` hooks, its references), once: an input
        that waits for the idle conversation keeps what its hooks made of
        it. The stored message keeps the text sent (the ordinary history
        keeps the selected content); the hooks' text with its excerpts is
        the run's provider text. ``None``: a hook handled it, or the hooks'
        text of a custom message references images, which a custom record
        cannot carry (dropped by name)."""
        prepare = self.prepare
        with self._lock:
            if item.key in self._prepared:
                return self._prepared[item.key][0]
            mark = self._next
        if prepare is None:
            ready: HeldInput | None = item
        else:
            ready = self._prepare(item, prepare)
        with self._lock:
            return self._prepared.setdefault(item.key, (ready, mark))[0]

    def _prepare(self, item: HeldInput, prepare: PreparePrompt) -> HeldInput | None:
        from pipy_harness.native.agent.content import ProductContent

        sent = item.message.content.value
        made = prepare(sent)
        if made is None:
            return None
        hooked, excerpts = made
        provider_text = excerpts
        if provider_text is None and hooked.content.value != sent:
            provider_text = hooked.content.value
        if item.record is None:
            message = AgentUserMessage(ProductContent(sent), hooked.images)
        else:
            if hooked.images:
                self._notify(
                    "input hooks: 1 custom message(s) dropped (their text "
                    "references images, which a durable custom message cannot "
                    "carry)"
                )
                return None
            message = item.message
        return HeldInput(
            item.key, message, item.entry, item.mode, item.record, provider_text
        )

    def hold_entry(self, entry: CustomEntryRecord) -> None:
        """Hold a command's ``ctx.append_entry`` record (DE44zi) until the
        route commits it, before the inputs that command queued."""
        with self._lock:
            self._entries.append(entry)

    def entries(self) -> tuple[CustomEntryRecord, ...]:
        """The held ``ctx.append_entry`` records, in the order appended."""
        with self._lock:
            return tuple(self._entries)

    def taken_entry(self, entry: CustomEntryRecord) -> None:
        """Forget ``entry``: its commit is about to be made (a failing
        commit drops it, so it is never stored twice)."""
        with self._lock:
            self._entries = [held for held in self._entries if held is not entry]

    def notify(self, text: str) -> None:
        """A route notice (a held entry dropped, DE44zi)."""
        self._notify(text)

    def clear(self) -> None:
        """Forget every held message and input: another session replaces
        this one (the ordinary transition clears its extension inputs and
        its queued next-turn context, ``clear_extension_inputs``)."""
        with self._lock:
            self._held.clear()
            self._inputs.clear()
            self._entries.clear()
            self._prepared.clear()
            self._retained.clear()
            self._unsettled.clear()
            self._epoch += 1
            self._next += 1
            self._floor = self._next

    def taken(self, records: tuple[CustomMessageRecord, ...]) -> None:
        """Forget ``records``, the held ones a commit placed (more may have
        been held, or the list cleared by a transition, since); the commit
        stands, so a record already gone is no error."""
        with self._lock:
            placed = {id(record) for record in records}
            self._held = [item for item in self._held if id(item[1]) not in placed]


def _idle() -> bool:
    return False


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


def storable_entry(entry: CustomEntryRecord) -> bool:
    """Whether a store keeps ``entry``'s record exactly and every writer
    can write it (DE44zi), as :func:`durable` checks a message's."""
    from pipy_harness.native.durable.codec import OwnedJson
    from pipy_harness.native.durable.custom_messages import custom_entry_draft

    if type(entry.custom_type) is not str:
        return False
    try:
        OwnedJson(custom_entry_draft(entry))
        json.dumps(entry.payload(), ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError):
        return False
    return True


# Why a message is dropped when it is taken, and its notice.
_UNSTORABLE = {
    "nextTurn": "next-turn message(s)",
    "custom": "custom message(s)",
}


def _prompt(message: QueuedUserMessage) -> HeldInput | str:
    """A ``send_user_message`` prompt's input (``enqueue_extension_prompt``),
    else why it is dropped. Its text is stored as a typed prompt's (an
    unpaired surrogate included)."""
    content = message.content
    if type(content) is not str or not content.strip():
        return "dropped"
    from pipy_harness.native.agent.content import ProductContent

    return HeldInput(
        uuid.uuid4().hex, AgentUserMessage(ProductContent(content)), None, "prompt"
    )


def _custom_input(message: QueuedCustomMessage, mode: str) -> HeldInput | str:
    """A routed custom message's input (DE44zg): its record, placed as the
    run's input entry, else why it is dropped."""
    from pipy_harness.native.durable.custom_messages import (
        custom_user_message,
        input_entry_of,
    )

    converted = record(message, mode)
    if not durable(converted):
        return "unstorable:custom"
    return HeldInput(
        uuid.uuid4().hex,
        custom_user_message(converted),
        input_entry_of(converted),
        mode,
        converted,
    )


def _outcome(message: object, executing: bool) -> CustomMessageRecord | HeldInput | str:
    """``message``'s record or input to hold, else why it is dropped:
    ``"unstorable:<kind>"`` (no store keeps it exactly), ``"unrouted"``
    (only appended in the ordinary session) or ``"dropped"`` (its
    extension's values raise anything but an interrupt or an exit)."""
    from pipy_harness.native.extension_types import (
        QueuedCustomMessage,
        QueuedUserMessage,
    )

    try:
        if isinstance(message, QueuedUserMessage):
            return _prompt(message)
        if not isinstance(message, QueuedCustomMessage):
            return "dropped"
        routed = routing(message, executing)
        if routed is None:
            return "unrouted"
        if routed != "nextTurn":
            return _custom_input(message, routed)
        converted = record(message)
        return converted if durable(converted) else "unstorable:nextTurn"
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException:  # noqa: BLE001 - an extension's value drops its own message only
        return "dropped"


def _settle_all(
    held: NextTurnMessages, *outboxes: list[Any], executing: bool | None = None
) -> tuple[list[CustomMessageRecord], dict[str, int]]:
    """Take ``outboxes`` and settle each message on its own: the displayed
    records to show and how many were dropped for each reason (routed by
    ``executing``, else whether a run executes now). Returns no message, so
    each is released with this frame."""
    epoch, taken = held.take(*outboxes)
    if executing is None:
        executing = held.executing()
    shown: list[CustomMessageRecord] = []
    dropped: dict[str, int] = {}
    try:
        for number, message in taken:
            outcome = _outcome(message, executing)
            if isinstance(outcome, str):
                held.settle(epoch, number, None)
                dropped[outcome] = dropped.get(outcome, 0) + 1
                continue
            held.settle(epoch, number, outcome)
            if isinstance(outcome, CustomMessageRecord):
                shown.append(outcome)
            elif outcome.record is not None:
                shown.append(outcome.record)
    finally:
        # An interrupt ending this drain early drops the rest, never blocks it.
        for number, _message in taken:
            held.settle(epoch, number, None)
    return shown, dropped


def route_queued(
    runtime: _ExtensionRuntime,
    notify: Callable[[str], None],
    after: str,
    held: NextTurnMessages | None,
    *,
    executing: bool | None = None,
) -> None:
    """Take every message waiting in the extensions' outboxes: next-turn
    custom messages and inputs (DE44zg) wait in ``held``; one no store
    accepts is dropped with its own notice (``after`` names the code that
    ran), one without a routing with another, one whose values raise as
    any other message without ``held``. Everything waiting is taken, not
    only what this command or hook queued: RPC runs commands concurrently
    and the outboxes are shared, so a message cannot be attributed. A
    message is released (its finalizer is extension code and may wait for
    another command's drop) and shown only after the lock."""
    if held is None:
        taken = len(_popped(runtime.outbox)) + len(_popped(runtime.custom_outbox))
        counts = {"dropped": taken} if taken else {}
    else:
        shown, counts = _settle_all(
            held, runtime.outbox, runtime.custom_outbox, executing=executing
        )
        for converted in shown:
            held.show(converted, drawn=converted.input is None)
    _notify_dropped(notify, after, counts)


def _popped(outbox: list[Any]) -> list[Any]:
    """Everything waiting in ``outbox``, taken with plain ``pop`` calls."""
    taken: list[Any] = []
    while True:
        try:
            taken.append(outbox.pop(0))
        except IndexError:
            return taken


def _notify_dropped(
    notify: Callable[[str], None], after: str, counts: Mapping[str, int]
) -> None:
    """One notice for each reason messages were dropped."""
    for kind, label in _UNSTORABLE.items():
        if count := counts.get(f"unstorable:{kind}"):
            notify(
                f"{after}: {count} {label} dropped (a durable store cannot "
                "keep them exactly)"
            )
    if unrouted := counts.get("unrouted"):
        notify(
            f"{after}: {unrouted} custom message(s) without a routing dropped "
            "(the ordinary session appends them outside any run; a durable "
            "session does not)"
        )
    if failed := counts.get("dropped"):
        notify(
            f"{after}: {failed} queued message(s) dropped (a durable "
            "session does not deliver them)"
        )


__all__ = [
    "HeldInput",
    "NextTurnMessages",
    "durable",
    "next_turn",
    "record",
    "rendered_lines",
    "route_queued",
    "routing",
    "storable_entry",
]
