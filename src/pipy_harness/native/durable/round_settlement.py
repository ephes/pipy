"""Settling a closed tool round in call order (DE25b, Pi 1.5 ``finishToolRound``).

Adapted from Pi durable harness/generation.ts at
f9a26365568127461c47a07a37dcb42c140a3ac5, MIT Copyright (c) 2025
Mario Zechner; see UPSTREAM-LICENSE.txt.

When every call of a round has a result, the generation settles the
round, in this order (Pi ``finishToolRound``):

- **terminate**: every result of the round, or an ``afterTools`` task (B33,
  ``hook_tasks``), asks to terminate (a result
  the harness wrote, such as an unoffered call's ``tool_unavailable``,
  never does). The run ends with the round's tool-calling answer, at the
  final boundary, without another request. When the agent selects
  ``afterRun`` the run is held for its run-end tasks instead (``finish``
  with reason ``terminate``; the last entry is the round's newest result).
- **turn limit**: the agent's ``maxTurns`` counts the run's tool rounds;
  the round that reaches it ends the run like a failure
  (``turn_limit``, detail ``"<n> turn(s)"``), under ``afterFailedRun``,
  without another request and without ``afterRun``.
- **malformed calls** (pipy, DE44i): a store the ordinary binding created
  ends the run like a failure on the third malformed call in a row
  (``tool_malformed``, detail ``"3 consecutive malformed tool calls"``),
  under ``afterFailedRun`` and without another request; see
  ``tool_stops``. Pi has no such stop.
- otherwise the run goes on to its ``postTools`` boundary and the next
  request (``generation._post_tools``).

A terminate result no longer holds the calls after it: every call of a
round runs (or settles ``tool_unavailable``), as in Pi.

Native continues a run in the same generation, so the run's turns are the
rounds this generation closed: the round's request turn index less the
generation's first one, plus one. A run continued by a linked retry
generation counts from the retry, as Pi's ``startRun`` does; an ``onYield``
continuation starts the count over at its first request (DE25c2).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .generation_run_end import finish_checkpoint, hold_run

if TYPE_CHECKING:
    from pipy_harness.native.agent.messages import AgentToolResultMessage
    from pipy_harness.native.agent.request import AgentProviderRequestSnapshot

    from .generation import _Generation
    from .generation_agent import AgentSource
    from .scheduler import TaskRuntime, TaskTx

Tree = dict[str, Any]


@dataclass(frozen=True, slots=True)
class RoundAgent:
    """What settling a round reads from the phase's agent before its commit
    (Pi reads ``maxTurns`` and ``asksAfterRun`` from the phase's agent, so a
    ``configure()`` during the round applies at its end)."""

    max_turns: int | None = None
    after_run: bool = False
    after_tools: bool = False
    # An ``afterTools`` task asked to end the run (B33).
    terminate: bool = False


async def round_agent(source: AgentSource | None, runtime: TaskRuntime) -> RoundAgent:
    """The phase agent's ``maxTurns`` and whether it selects ``afterRun``;
    without an agent source neither applies."""
    if source is None:
        return RoundAgent()
    from .generation_tasks import GENERATION_NAME
    from .hooks import _resolve, agent_selects

    agent, _ = await _resolve(source, runtime)
    return RoundAgent(
        agent.max_turns,
        agent_selects(agent, GENERATION_NAME, "afterRun"),
        agent_selects(agent, GENERATION_NAME, "afterTools"),
    )


def run_turns(
    snapshot: AgentProviderRequestSnapshot,
    initial: AgentProviderRequestSnapshot,
    base: int | None = None,
) -> int:
    """The run's tool rounds, this one included (Pi ``LiveRun.turns``);
    after an ``onYield`` continuation they count from its first request
    (``base``, DE25c2)."""
    start = initial.request.provider_turn_index if base is None else base
    turns = snapshot.request.provider_turn_index - start
    if turns < 0:
        raise ValueError("A round precedes its generation's first request")
    return turns + 1


def terminates(results: tuple[tuple[int | None, AgentToolResultMessage], ...]) -> bool:
    """Every call of the round asks to terminate (Pi: ``false`` is a no-op)."""
    return bool(results) and all(message.terminate for _, message in results)


def turn_detail(turns: int) -> str:
    return "1 turn" if turns == 1 else f"{turns} turns"


@dataclass(slots=True)
class Settlement:
    """A round end read before the settling commit's first table write."""

    kind: str  # "terminate" | "turn_limit" | "tool_malformed"
    assistant: int
    last: int
    turns: int
    detail: str | None = None
    run: Any = None
    boundary: Any = None
    retried: Any = None
    failure: Any = None
    held: Any = None


async def prepare_settlement(
    driver: _Generation,
    tx: TaskTx,
    current: Tree,
    agent: RoundAgent,
    round_value: Tree,
    snapshot: AgentProviderRequestSnapshot,
    initial: AgentProviderRequestSnapshot,
    results: tuple[tuple[int | None, AgentToolResultMessage], ...],
) -> Settlement | None:
    """The round's ending, or ``None`` when the run goes on (reads only)."""
    from .generation_yield import turn_base
    from .tool_history import PREPARE_DOC

    assistant = round_value["assistant"]
    last = max([assistant, *(id for id, _ in results if id is not None)])
    following = (await tx.doc(PREPARE_DOC)).snapshot().thaw()
    turns = run_turns(snapshot, initial, turn_base(following))
    if agent.terminate or terminates(results):
        settlement = Settlement("terminate", assistant, last, turns)
        settlement.held = await hold_run(tx, current, driver, agent.after_run)
        if settlement.held is not None:
            if driver.catalog is not None:
                from .submissions import prepare_attempt

                # A retry holding its handed-over run records its attempt.
                settlement.retried = await prepare_attempt(
                    tx._tx, current["conversationId"], current["id"]
                )
            return settlement
        if await driver._run_of(tx, current):
            from .inbox import prepare_boundary, queue_modes
            from .submissions import active_run

            cid = current["conversationId"]
            settlement.run = await active_run(tx._tx, cid, current["id"])
            if driver._consumes_inbox():
                settlement.boundary = await prepare_boundary(
                    tx._tx, cid, queue_modes(driver.queue_modes)
                )
        if driver.catalog is not None:
            from .submissions import prepare_attempt

            settlement.retried = await prepare_attempt(
                tx._tx, current["conversationId"], current["id"]
            )
        return settlement
    from .tool_stops import MALFORMED_REASON, malformed_detail, malformed_stop

    limit = await malformed_stop(tx, current["id"])
    if limit is not None:
        settlement = Settlement(MALFORMED_REASON, assistant, last, turns)
        settlement.detail = malformed_detail(limit)
    elif agent.max_turns is not None and turns >= agent.max_turns:
        settlement = Settlement("turn_limit", assistant, last, turns)
        settlement.detail = turn_detail(turns)
    else:
        return None
    settlement.failure = await driver._failure(tx, current)
    return settlement


def settlement_boundaries(settlement: Settlement | None) -> tuple[Any, ...]:
    """The boundaries an ending applies, which a handoff's reset heads."""
    if settlement is None:
        return ()
    failure = settlement.failure
    return (settlement.boundary, None if failure is None else failure.boundary)


async def settle_round(
    tx: TaskTx, current: Tree, settlement: Settlement, reset: int | None = None
) -> Tree:
    """Write the round's ending; the generation completes with the round's
    answer (Pi's ``finishToolRound`` result), or moves to ``finish``. A
    handoff's ``reset`` is the run's last entry."""
    if reset is not None:
        settlement.last = reset
    if settlement.held is not None:
        # Pi holdRun with reason terminate: the answer is the round's
        # tool-calling answer and the last entry its newest result (or its
        # handoff's reset).
        first = settlement.held.first
        settlement.held.apply(tx, settlement.assistant, settlement.last)
        if settlement.retried is not None:
            from .submissions import record_attempt

            await record_attempt(
                tx._tx,
                current["conversationId"],
                settlement.retried,
                answer=settlement.assistant,
                end=False,
            )
        checkpoint = finish_checkpoint(
            "terminate",
            settlement.assistant if first is None else first,
            settlement.assistant,
            settlement.last,
        )
        return {"status": "running", "checkpoint": checkpoint}
    cid = current["conversationId"]
    if settlement.kind == "terminate":
        if settlement.run is not None:
            await end_answered(tx, cid, settlement.run, settlement.boundary, settlement)
        if settlement.retried is not None:
            from .submissions import record_attempt

            await record_attempt(
                tx._tx,
                cid,
                settlement.retried,
                answer=settlement.assistant,
                last=settlement.last,
            )
    elif settlement.failure is not None:
        from .submissions import end_failed_run

        await end_failed_run(
            tx._tx, settlement.failure, settlement.kind, detail=settlement.detail
        )
    result = {"entryId": settlement.assistant}
    return {"status": "terminal", "outcome": {"status": "completed", "result": result}}


async def end_answered(
    tx: TaskTx, cid: int, run: Any, boundary: Any, settlement: Settlement
) -> None:
    """Pi: the terminated run settles ``done`` with the round's answer, then
    the final boundary; its selected users start the next run."""
    from .inbox import apply_boundary
    from .submissions import end_run, start_successor

    await end_run(tx._tx, cid, run, answer=settlement.assistant, end=settlement.last)
    if boundary is None:
        return
    placed = await apply_boundary(tx._tx, boundary, "final")
    if placed.users:
        await start_successor(tx._tx, cid, placed.users, placed.first)


@dataclass(frozen=True, slots=True)
class RoundControls:
    """The round's ``add_tools`` in call order and its last ``handoff``
    (Pi ``finishToolRound``); a result the harness wrote has none."""

    added: tuple[str, ...] = ()
    handoff: str | None = None


def round_controls(
    results: tuple[tuple[int | None, AgentToolResultMessage], ...],
) -> RoundControls:
    added = tuple(name for _, message in results for name in message.add_tools)
    handoff = next(
        (m.handoff for _, m in reversed(results) if m.handoff is not None), None
    )
    return RoundControls(added, handoff)


async def apply_controls(
    driver: _Generation,
    tx: TaskTx,
    controls: RoundControls,
    boundaries: tuple[Any, ...],
) -> int | None:
    """Write the round's controls before its ending (after every table
    read): ``add_tools`` into the conversation's agent, then the handoff's
    ``pi.reset`` entry, whose user message starts a new context. The reset
    precedes every queued item the boundaries place, so stale writes settle
    against it (Pi). Returns the reset's entry ID."""
    if controls.added and driver.agent:
        # Without an agent nothing reads the tool list (DE21c).
        from .agent import AGENT_DOC, add_tool_names

        add_tool_names(await tx.doc(AGENT_DOC), controls.added)
    if controls.handoff is None:
        return None
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentUserMessage

    from .generation import message_entry

    draft = message_entry(AgentUserMessage(ProductContent(controls.handoff)))
    entry = await tx.append_entry({**draft, "kind": RESET_KIND, "head": "self"})
    for boundary in boundaries:
        if boundary is not None:
            boundary.head = entry.id
    return int(entry.id)


# Pi ``ResetEntry``: a new context whose first message is the user's.
RESET_KIND = "pi.reset"
