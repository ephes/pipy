"""Run-end tasks of a generation that answered (DE22d2, bridge U43).

Adapted from Pi durable 1.5.0 (``f9a26365``) ``harness/generation.ts``
(``finish``, ``drain``, ``holdRun``, ``prepareRunEndTasks``,
``endAnsweredRun``, ``endAnsweredCutOff``), MIT Copyright (c) 2025 Mario
Zechner; see UPSTREAM-LICENSE.txt.

A generation whose agent selects an ``afterRun`` hook does not end with its
final answer. The answer's commit stores the answer and moves to ``finish``
(the run is answered; native generation version 2). ``finish`` asks the
``afterRun`` hooks for tasks and creates them, owned by the generation, in
the commit that moves to ``drain``, which waits until every one of them is
terminal, whatever its outcome. Then the generation completes with the
answer. Until then the generation is not terminal, so its conversation stays
busy. A crash in ``finish`` asks the hooks again (nothing was created yet);
once ``drain`` is stored they are never asked again.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .codec import OwnedJson
from .generation_tasks import GENERATION_VERSION, generation_row
from .hook_tasks import (
    HOOK_WAIT_PHASES,
    Prepared,
    admitted,
    create_all,
    prepare_all,
    read_hook_wait,
    requests,
    waiting,
)
from .records import safe_integer

if TYPE_CHECKING:
    from .generation import _Generation
    from .hooks import HookRunner
    from .run_ends import RunCut
    from .scheduler import TaskContext, TaskRuntime, TaskTx

Tree = dict[str, Any]
FINISH = "finish"
DRAIN = "drain"
RUN_END_PHASES = frozenset({FINISH, DRAIN})
# Every phase whose checkpoint is plain JSON, not a canonical frame.
PLAIN_PHASES = RUN_END_PHASES | HOOK_WAIT_PHASES
# The phases that wait for tasks a hook asked for.
WAIT_PHASES = HOOK_WAIT_PHASES | {DRAIN}
# Pi ``RunSummary.reason``.
REASONS = frozenset({"answer", "terminate"})


def _invalid(message: str = "Run-end checkpoint is incompatible") -> ValueError:
    return ValueError(message)


def _summary(value: object) -> Tree:
    if type(value) is not dict or set(value) != {"reason", "first", "answer", "last"}:
        raise _invalid()
    if value["reason"] not in REASONS:
        raise _invalid()
    for key in ("first", "answer", "last"):
        safe_integer(value[key])
    return dict(value)


def read_finish(checkpoint: object) -> Tree:
    """The run summary of a ``finish`` checkpoint."""
    if type(checkpoint) is not dict or set(checkpoint) != {"phase", "run"}:
        raise _invalid()
    if checkpoint["phase"] != FINISH:
        raise _invalid()
    return _summary(checkpoint["run"])


def read_drain(checkpoint: object) -> tuple[int, list[int]]:
    """The answer and the run-end task IDs of a ``drain`` checkpoint."""
    if type(checkpoint) is not dict or set(checkpoint) != {"phase", "answer", "tasks"}:
        raise _invalid()
    if checkpoint["phase"] != DRAIN or type(checkpoint["tasks"]) is not list:
        raise _invalid()
    answer = safe_integer(checkpoint["answer"])
    tasks = [safe_integer(id) for id in checkpoint["tasks"]]
    if not tasks or len(tasks) != len(set(tasks)):
        raise _invalid()
    return answer, tasks


def read_run_end(checkpoint: object, version: object = GENERATION_VERSION) -> None:
    """Validate a stored checkpoint of one of ``PLAIN_PHASES`` in a record of
    ``version``; only version 2 has these phases."""
    if version != GENERATION_VERSION:
        raise _invalid()
    phase = checkpoint.get("phase") if type(checkpoint) is dict else None
    if phase == FINISH:
        read_finish(checkpoint)
    elif phase == DRAIN:
        read_drain(checkpoint)
    elif type(checkpoint) is dict and phase in HOOK_WAIT_PHASES:
        read_hook_wait(checkpoint)
    else:
        raise _invalid()


def finish_checkpoint(reason: str, first: int, answer: int, last: int) -> Tree:
    run = {"reason": reason, "first": first, "answer": answer, "last": last}
    return {"phase": FINISH, "run": _summary(run)}


@dataclass(frozen=True, slots=True)
class Held:
    """An answer that holds its run for the run-end tasks (Pi ``holdRun``)."""

    first: int | None
    # A product run's ``pipy.run`` document (DE25c), else ``None``.
    run: Any = None

    def apply(self, tx: TaskTx, answer: int, last: int) -> None:
        """Settle a product run's inputs ``done`` and mark it held."""
        if self.run is not None:
            from .product_hold import hold

            hold(tx, self.run, answer, last)

    def finish(self, answer: int) -> Tree:
        first = answer if self.first is None else self.first
        checkpoint = finish_checkpoint("answer", first, answer, answer)
        return {"status": "running", "checkpoint": checkpoint}


async def hold_run(
    tx: TaskTx, current: Tree, driver: _Generation, held: bool
) -> Held | None:
    """Read what holding the run needs, before the answer's first write."""
    if not held:
        return None
    from .conversation_inputs import child_run

    if driver.catalog is not None or await child_run(tx._tx, current):
        # DE25c: a product generation holds only the run it controls; a
        # child run's generation holds its own (DE31c).
        from .product_hold import run_to_hold

        run = await run_to_hold(tx, current, driver)
        return None if run is None else Held(run["first"], run)
    return Held(await run_first(tx, current["id"]))


async def run_first(tx: TaskTx, task_id: int) -> int | None:
    """The run's first entry, read before the answer's first table write.

    Native generations without a product run record no ``first``: the run
    starts at the newest user message before the generation's first own
    entry. Without one (``None``), the answer is the first entry, as Pi does
    for a run started before ``first`` was recorded.
    """
    entries = sorted(await tx.entries(), key=lambda entry: entry.id)
    own = next((e.id for e in entries if e.to_tree().get("byTaskId") == task_id), None)
    first = None
    for entry in entries:
        if own is not None and entry.id >= own:
            break
        if entry.to_tree()["kind"] == "pi.user":
            first = entry.id
    return first


async def finish(
    driver: _Generation, record: Tree, runtime: TaskRuntime, context: TaskContext
) -> None:
    """Ask the ``afterRun`` hooks for tasks and create them, as the
    generation's children, in the commit that moves to ``drain``; without
    any, end the run now."""
    from .generation_tasks import GENERATION_NAME
    from .hooks import phase_hooks

    checkpoint = record["state"]["checkpoint"]
    run = read_finish(checkpoint)
    if runtime.cut_off_too_often(record):
        await _end_cut_off(driver, record, runtime, run["answer"])
        return
    hooks: HookRunner = await phase_hooks(
        driver._source(runtime), runtime, context, GENERATION_NAME
    )
    prepared: list[Prepared] = []

    async def ask(handler: Any) -> None:
        asked = await hooks.call(handler, dict(run))
        prepare_all(hooks.registry, requests(asked, "afterRun"), prepared, "afterRun")

    await hooks.each("afterRun", ask)
    if context.signal.cancelled:
        return
    if not prepared:
        await _end_answered(driver, runtime, checkpoint, run["answer"])
        return

    async def create(tx: TaskTx, current: Tree) -> Tree:
        from .product_hold import held_run

        _same(current, checkpoint)
        held = None if driver.catalog is None else await held_run(tx, current)
        tasks = await create_all(tx, prepared)
        if held is not None:
            held["afterRun"] = {"tasks": list(tasks)}
        return waiting({"phase": DRAIN, "answer": run["answer"], "tasks": tasks})

    await runtime.commit(create)


async def drain(
    driver: _Generation, record: Tree, runtime: TaskRuntime, context: TaskContext
) -> None:
    """The run-end tasks are terminal, whatever their outcomes: end the run."""
    checkpoint = record["state"]["checkpoint"]
    answer, _ = read_drain(checkpoint)
    if runtime.cut_off_too_often(record):
        await _end_cut_off(driver, record, runtime, answer)
        return
    await _end_answered(driver, runtime, checkpoint, answer)


def _same(current: Tree, checkpoint: Tree) -> None:
    if OwnedJson(current["state"]["checkpoint"]) != OwnedJson(checkpoint):
        raise _invalid("The generation moved past its run-end phase")


def _completed(answer: int) -> Tree:
    return {
        "status": "terminal",
        "outcome": {"status": "completed", "result": {"entryId": answer}},
    }


async def _end_answered(
    driver: _Generation,
    runtime: TaskRuntime,
    checkpoint: Tree,
    answer: int,
    *,
    cut: RunCut | None = None,
    on_end: Callable[[TaskTx], None] | None = None,
) -> None:
    """Pi ``endAnsweredRun``: the generation completes with its answer; a
    held product run ends, at the final boundary unless ``cut`` off. ``on_end``
    sees the ending commit's transaction (its DE39b report)."""
    from .product_hold import end_held

    async def ended(tx: TaskTx, current: Tree) -> Tree:
        _same(current, checkpoint)
        if on_end is not None:
            on_end(tx)
        await end_held(driver, tx, current, boundary=cut is None, cut=cut)
        return _completed(answer)

    await runtime.commit(ended)


async def _end_cut_off(
    driver: _Generation, record: Tree, runtime: TaskRuntime, answer: int
) -> None:
    """Pi ``endAnsweredCutOff``: the run answered, so a ``finish`` or
    ``drain`` cut off the restart limit times ends ``completed``, without the
    tasks it would still have waited for, and reports ``task_interrupted``
    (``restart_limit``, with the stored restart count) once that stored."""
    from .restart_policy import cut_off_count
    from .scheduler_reports import interrupted

    checkpoint = record["state"]["checkpoint"]
    text = (
        "The generation was interrupted "
        + cut_off_count(record["restarts"])
        + " in its "
        + checkpoint["phase"]
        + " phase"
    )
    restarts = record.get("restarts")

    def report(tx: TaskTx) -> None:
        interrupted(tx, runtime, text, "restart_limit", restarts)

    await _end_answered(
        driver, runtime, checkpoint, answer, cut="restart_limit", on_end=report
    )


def run_end_wait(
    current: Tree,
    state: Tree | None,
    tasks: list[Tree],
    conversations: list[Tree],
    staged: list[Tree],
    staged_conversations: list[Tree],
) -> bool:
    """Admit ``finish`` → ``drain``: the generation waits on new run-end
    children it owns; ``settle`` → ``yield`` and ``tools`` → ``afterTools``,
    which wait on hook tasks likewise (B33); and ``prepare`` → its blocking
    compaction (DE29f1). ``False`` for any other transition."""
    if type(state) is not dict or state.get("status") != "waiting":
        return False
    checkpoint = state.get("checkpoint")
    if type(checkpoint) is dict and checkpoint.get("phase") == "prepare":
        from .generation_compaction import blocking_wait

        return blocking_wait(
            current, state, tasks, conversations, staged, staged_conversations
        )
    if type(checkpoint) is not dict or checkpoint.get("phase") not in WAIT_PHASES:
        return False
    from .scheduler import UnsupportedTaskExecution, _owned

    try:
        if (
            not generation_row(current)
            or current["version"] != GENERATION_VERSION
            or _owned(current, tasks, conversations)
            or staged_conversations
            or state.get("policy") != "allSettled"
            or set(state) != {"status", "checkpoint", "on", "policy"}
        ):
            raise _invalid()
        ids = _new_wait(current, checkpoint)
        existing = {task["id"] for task in tasks}
        if state["on"] != ids or ids != [child["id"] for child in staged]:
            raise _invalid()
        for child in staged:
            if (
                child["id"] in existing
                or type(child["kind"]) is not str
                or child["kind"].startswith("pi.")
                or child.get("owner") != current["id"]
                or child["conversationId"] != current["conversationId"]
                or child["background"]
                or child["abortRequested"]
                or child.get("abandonOnRestart")
                or child["state"].get("status") != "pending"
            ):
                raise _invalid()
    except (ValueError, TypeError, KeyError):
        raise UnsupportedTaskExecution(
            "A run-end wait requires new run-end tasks the generation owns"
        ) from None
    return True


def _new_wait(current: Tree, checkpoint: Tree) -> list[int]:
    """The task IDs of a wait ``current`` may move to."""
    if checkpoint["phase"] != DRAIN:
        return admitted(current, checkpoint)
    run = read_finish(current["state"]["checkpoint"])
    answer, ids = read_drain(checkpoint)
    if answer != run["answer"]:
        raise _invalid()
    return ids


def waited_tasks(checkpoint: Tree) -> list[int]:
    """The hook tasks a ``drain``, ``yield`` or ``afterTools`` checkpoint
    waits for; none for any other phase."""
    if checkpoint.get("phase") == DRAIN:
        return read_drain(checkpoint)[1]
    if checkpoint.get("phase") in HOOK_WAIT_PHASES:
        return read_hook_wait(checkpoint)
    return []


def reconcile_run_end(tx: Any, rows: list[Tree]) -> list[Tree]:
    """Wake each generation whose hook tasks (``drain``, ``yield``,
    ``afterTools``) are all terminal, and each one whose blocking compaction is (DE29f1)."""
    from .tool_graph import overlay

    rows = overlay(rows, tx)
    by_id = {row["id"]: row for row in rows}
    for row in tuple(rows):
        state = row["state"]
        checkpoint = state.get("checkpoint")
        if (
            not generation_row(row)
            or row["version"] != GENERATION_VERSION
            or row["abortRequested"]
            or state["status"] != "waiting"
            or type(checkpoint) is not dict
        ):
            continue
        if checkpoint.get("phase") == "prepare" and "compacted" in checkpoint:
            from .generation_compaction import wake_blocked

            woken = wake_blocked(row, by_id)
            if woken is not None:
                tx.set_task({**row, "state": woken})
                rows = overlay(rows, tx)
            continue
        if checkpoint.get("phase") not in WAIT_PHASES:
            continue
        try:
            ids = waited_tasks(checkpoint)
        except (ValueError, TypeError):
            continue
        children = [by_id.get(id) for id in ids]
        if any(
            child is None
            or child.get("owner") != row["id"]
            or child["state"]["status"] != "terminal"
            for child in children
        ):
            continue
        tx.set_task({**row, "state": {"status": "pending", "checkpoint": checkpoint}})
        rows = overlay(rows, tx)
    return rows
