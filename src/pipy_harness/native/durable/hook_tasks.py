"""Tasks that generation hooks ask for (Pi 1.12 ``HookTask``, bridge B33).

Adapted from Pi durable 1.12.0 (``145f6b3a``) ``harness/generation.ts``
(``prepareHookTasks``, ``createHookTasks``, ``finishToolRound``, the
``afterTools`` and ``yield`` phases, ``concludeAnswer``) and
``harness/live.ts`` (``answerOf``), MIT Copyright (c) 2025 Mario Zechner;
see UPSTREAM-LICENSE.txt.

Three hooks may return ``{"tasks": [hook_task(task, input), ...]}``. The
generation creates the tasks as its children and waits for them:

- ``afterRun``: a run that answered ends once they are terminal
  (``generation_run_end``).
- ``afterTools``: every call of a round is terminal. The round ends once the
  tasks are; one that completes with ``{"terminate": True}`` ends the run,
  as a round whose calls all asked to terminate.
- ``onYield``: the final answer is appended and the run's inputs stay open.
  The first task, in creation order, that completes with ``{"continue":
  text}`` continues the run; otherwise the answer stands.

A crash before the commit that creates the tasks asks the hooks again; after
it they are never asked again. A run whose answer waits in ``yield`` has
answered: aborted, faulted or cut off there, its inputs settle ``done``.

Checkpoints: ``{"phase": "yield", "answer", "tasks"}`` and ``{"phase":
"afterTools", "round", "tasks"}``, whose ``round`` is the unchanged ``tools``
checkpoint the round ends with. They are phases of generation version 2
(native difference: Pi counts them as version 3); an older pipy refuses a
generation it finds in one of them.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .codec import OwnedJson
from .records import safe_integer
from .tasks import Task, define_task

if TYPE_CHECKING:
    from .generation import _Generation
    from .hooks import HookRunner
    from .scheduler import TaskContext, TaskRuntime, TaskTx

Tree = dict[str, Any]
YIELD = "yield"
AFTER_TOOLS = "afterTools"
HOOK_WAIT_PHASES = frozenset({YIELD, AFTER_TOOLS})


@dataclass(frozen=True, slots=True)
class HookTask:
    """A task a hook asks for (Pi ``HookTask``).

    Only ``task.name`` selects what is created: the task is created from the
    definition its extension installed in the phase's registry snapshot.
    """

    task: Task[Any, Any, Any]
    input: object


def hook_task(task: Task[Any, Any, Any], input: object) -> HookTask:
    """Pi ``hookTask(task, input)``."""
    return HookTask(task, input)


@dataclass(frozen=True, slots=True)
class Prepared:
    """A task a hook asked for, checked and ready to create."""

    definition: Task[Any, Any, Any]
    input: object


def requests(value: object, hook: str) -> tuple[HookTask, ...]:
    """The tasks a hook's ``{"tasks": [...]}`` asks for; ``None`` asks for
    none."""
    if value is None:
        return ()
    if type(value) is not dict or set(value) != {"tasks"}:
        raise TypeError(f"An {hook} hook returns None or {{'tasks': [...]}}")
    tasks = value["tasks"]
    if type(tasks) not in (list, tuple) or any(
        type(task) is not HookTask for task in tasks
    ):
        raise TypeError(f"{hook} tasks are hook_task() values")
    return tuple(tasks)


def _prepare(registry: Any, request: HookTask, hook: str) -> Prepared:
    """Pi ``prepareHookTasks`` for one request, off the line."""
    name = request.task.name if type(request.task) is Task else None
    if type(name) is not str:
        raise TypeError(f"An {hook} task request names a task definition")
    if name.startswith("pi."):
        raise ValueError(f"An {hook} hook cannot start the built-in task {name}")
    installed = None if registry is None else registry.task(name)
    if installed is None:
        raise ValueError(f"Task {name} is not installed")
    input = OwnedJson(request.input).thaw()
    checkpoint = installed.initial(OwnedJson(input).thaw())
    if inspect.iscoroutine(checkpoint):
        checkpoint.close()
        raise TypeError(f"Task {name} initial() must return synchronous JSON")
    owned = OwnedJson(checkpoint).thaw()
    phase = owned.get("phase") if type(owned) is dict else None
    if type(phase) is not str or phase not in installed.phases:
        raise ValueError(f"Task {name} starts at the unknown phase {phase}")
    # Created from the installed definition with this checkpoint, so its
    # initial() runs once, off the line.
    definition: Task[Any, Any, Any] = define_task(
        installed.name,
        installed.version,
        lambda _input: OwnedJson(owned).thaw(),
        dict(installed.phases),
        installed.abort,
        support=installed.support,
        migrate=installed.migrate,
    )
    return Prepared(definition, input)


def prepare_all(
    registry: Any, asked: tuple[HookTask, ...], prepared: list[Prepared], hook: str
) -> None:
    """Add the requests that pass; raise the rejections, which ``each``
    reports against the hook's extension."""
    rejected: list[Exception] = []
    for request in asked:
        try:
            prepared.append(_prepare(registry, request, hook))
        except Exception as error:  # noqa: BLE001 - reported with the hook's extension
            rejected.append(error)
    if len(rejected) == 1:
        raise rejected[0]
    if rejected:
        raise ExceptionGroup(
            f"{len(rejected)} {hook} task requests were rejected", rejected
        )


async def create_all(tx: TaskTx, prepared: list[Prepared]) -> list[int]:
    """Create the tasks as children of the generation (Pi ``createHookTasks``)."""
    return [await tx.create_task(item.definition, item.input) for item in prepared]


def waiting(checkpoint: Tree) -> Tree:
    """The state that waits for the checkpoint's tasks, whatever their
    outcomes."""
    return {
        "status": "waiting",
        "checkpoint": checkpoint,
        "on": list(checkpoint["tasks"]),
        "policy": "allSettled",
    }


def _invalid() -> ValueError:
    return ValueError("Hook task checkpoint is incompatible")


def task_ids(checkpoint: Tree) -> list[int]:
    if type(checkpoint["tasks"]) is not list:
        raise _invalid()
    ids = [safe_integer(id) for id in checkpoint["tasks"]]
    if not ids or len(ids) != len(set(ids)):
        raise _invalid()
    return ids


def read_yield(checkpoint: object) -> tuple[int, list[int]]:
    """The answer and the deciding tasks of a ``yield`` checkpoint."""
    if (
        type(checkpoint) is not dict
        or set(checkpoint) != {"phase", "answer", "tasks"}
        or checkpoint["phase"] != YIELD
    ):
        raise _invalid()
    return safe_integer(checkpoint["answer"]), task_ids(checkpoint)


def waiting_answer(record: Tree) -> int | None:
    """The answer a generation waits with in ``yield``, if it does."""
    state = record["state"]
    checkpoint = state.get("checkpoint")
    if type(checkpoint) is not dict or checkpoint.get("phase") != YIELD:
        return None
    return read_yield(checkpoint)[0]


def read_after_tools(checkpoint: object) -> tuple[Tree, list[int]]:
    """The round's ``tools`` checkpoint and the hooks' tasks."""
    if (
        type(checkpoint) is not dict
        or set(checkpoint) != {"phase", "round", "tasks"}
        or checkpoint["phase"] != AFTER_TOOLS
        or type(checkpoint["round"]) is not dict
        or checkpoint["round"].get("phase") != "tools"
    ):
        raise _invalid()
    return checkpoint["round"], task_ids(checkpoint)


def read_hook_wait(checkpoint: Tree) -> list[int]:
    """Validate a stored checkpoint of either phase; its task IDs."""
    if checkpoint.get("phase") == YIELD:
        return read_yield(checkpoint)[1]
    return read_after_tools(checkpoint)[1]


def round_checkpoint(checkpoint: Tree) -> Tree:
    """The ``tools`` checkpoint inside an ``afterTools`` one, else itself."""
    if checkpoint.get("phase") != AFTER_TOOLS:
        return checkpoint
    return read_after_tools(checkpoint)[0]


def round_row(row: Tree) -> Tree:
    """A generation in ``afterTools`` as its round's readers know it: in the
    ``tools`` phase. Any other row is returned unchanged."""
    checkpoint = row["state"].get("checkpoint")
    if type(checkpoint) is not dict or checkpoint.get("phase") != AFTER_TOOLS:
        return row
    state = {"status": "running", "checkpoint": round_checkpoint(checkpoint)}
    return {**row, "state": state}


def admitted(current: Tree, checkpoint: Tree) -> list[int]:
    """The tasks a new wait names, if ``current`` may move to it: from
    ``settle`` to ``yield``, from ``tools`` to ``afterTools`` with its round."""
    saved = current["state"]["checkpoint"]
    if checkpoint.get("phase") == YIELD:
        if saved.get("phase") != "settle":
            raise _invalid()
        return read_yield(checkpoint)[1]
    stored, ids = read_after_tools(checkpoint)
    if OwnedJson(stored) != OwnedJson(saved):
        raise _invalid()
    return ids


# afterTools ---------------------------------------------------------------


async def ask_after_tools(
    driver: _Generation, runtime: TaskRuntime, context: TaskContext
) -> list[Prepared]:
    """Ask the ``afterTools`` hooks once every call of the round is terminal
    (Pi ``finishToolRound``); a sequential round with a call to start asks
    nobody yet."""
    from .generation_tasks import GENERATION_NAME
    from .hooks import phase_hooks

    hooks: HookRunner = await phase_hooks(
        driver._source(runtime), runtime, context, GENERATION_NAME
    )
    prepared: list[Prepared] = []
    found: list[Any] = []

    async def read(tx: Any, _current: object) -> None:
        found.append(await tx.tool_round())

    await runtime.commit(read)
    round_value, _, _, results = found[0]
    if any("taskId" not in s and "entryId" not in s for s in round_value["slots"]):
        return prepared
    entries = tuple(id for id, _ in results if id is not None)

    async def ask(handler: Any) -> None:
        asked = await hooks.call(handler, round_value["assistant"], entries)
        prepare_all(hooks.registry, requests(asked, AFTER_TOOLS), prepared, AFTER_TOOLS)

    await hooks.each(AFTER_TOOLS, ask)
    return prepared


async def wait_after_tools(
    runtime: TaskRuntime, checkpoint: Tree, prepared: list[Prepared]
) -> None:
    """Create the hooks' tasks in the commit that moves to ``afterTools``."""

    async def create(tx: TaskTx, current: Tree) -> Tree:
        if OwnedJson(current["state"]["checkpoint"]) != OwnedJson(checkpoint):
            raise _invalid()
        tasks = await create_all(tx, prepared)
        return waiting({"phase": AFTER_TOOLS, "round": checkpoint, "tasks": tasks})

    await runtime.commit(create)


def _terminate(result: object) -> bool | None:
    """An ``afterTools`` task's decision: whether it ends the run, ``None``
    for a result that is no decision (Pi ``afterToolsDecision``)."""
    if result is None or result == {}:
        return False
    if type(result) is dict and set(result) == {"terminate"}:
        return True if result["terminate"] is True else None
    return None


async def tasks_terminate(
    driver: _Generation, runtime: TaskRuntime, context: TaskContext, ids: list[int]
) -> bool:
    """Whether a completed ``afterTools`` task asked to end the run. A result
    that is no decision is reported against the extension that installed
    the task, and the round ends as without it."""
    terminate = False
    unknown = []
    for id, outcome in zip(ids, await runtime.outcomes(ids), strict=True):
        if outcome["status"] != "completed":
            continue
        decision = _terminate(outcome.get("result"))
        if decision is None:
            unknown.append(id)
        terminate = terminate or decision is True
    if unknown:
        await _report_unknown(driver, runtime, unknown)
    return terminate


async def _report_unknown(
    driver: _Generation, runtime: TaskRuntime, ids: list[int]
) -> None:
    from .generation_agent import phase_snapshot
    from .scheduler_reports import phase_sink

    source = driver._source(runtime)
    registry = None if source is None else phase_snapshot(source, runtime).registry
    installed = (
        {}
        if registry is None
        else {task.name: extension for _, task, extension in registry.extension_tasks()}
    )
    kinds: list[str] = []

    async def read(tx: TaskTx, _current: object) -> None:
        for id in ids:
            found = await tx._tx.task(id)
            kinds.append("" if found is None else str(found.to_tree()["kind"]))

    await runtime.commit(read)
    report = phase_sink(runtime)
    for id, kind in zip(ids, kinds, strict=True):
        text = f"afterTools task {id} ({kind}) completed with no decision"
        report(TypeError(text), installed.get(kind))


async def round_of(tx: TaskTx, parent: Tree) -> Any:
    """``tx.tool_round()`` for a generation that waited in ``afterTools``."""
    from .scheduler import _tasks
    from .tool_graph import round_results

    return await round_results(tx._tx, round_row(parent), await _tasks(tx._tx))


# onYield ------------------------------------------------------------------


async def start_yield(
    driver: _Generation,
    tx: TaskTx,
    current: Tree,
    draft: Tree,
    prepared: list[Prepared],
) -> tuple[int, Tree]:
    """Append the answer and create the tasks that decide whether it stands:
    no boundary, the run's inputs still open. The run's document names the
    answer (Pi ``LiveRun.yield``), so any other ending settles them with it."""
    run = await _controlled(driver, tx, current)
    entry = await tx.append_entry(draft)
    tasks = await create_all(tx, prepared)
    if run is not None:
        run["yield"] = {"answer": entry.id, "tasks": list(tasks)}
    return entry.id, waiting({"phase": YIELD, "answer": entry.id, "tasks": tasks})


async def _controlled(driver: _Generation, tx: TaskTx, current: Tree) -> Any:
    """The run this generation controls, a child run's and one handed to a
    retry included; ``None`` without one."""
    from .conversation_inputs import child_run
    from .product_hold import run_to_hold

    if driver.catalog is None and not await child_run(tx._tx, current):
        return None
    return await run_to_hold(tx, current, driver)


def _continued(outcome: Tree) -> str | None:
    """The continuation an ``onYield`` task completed with, when it holds a
    valid user input (Pi ``yieldContinuation``; native inputs are text)."""
    from .generation_yield import continuation_text

    result = outcome.get("result")
    if outcome["status"] != "completed" or type(result) is not dict:
        return None
    try:
        return continuation_text(result.get("continue"))
    except (TypeError, ValueError):
        return None


async def decide_yield(
    driver: _Generation, record: Tree, runtime: TaskRuntime, context: TaskContext
) -> None:
    """The deciding tasks are terminal: continue the run, or end it with the
    answer (Pi's ``yield`` phase and ``concludeAnswer``)."""
    from .round_settlement import round_agent

    checkpoint = record["state"]["checkpoint"]
    answer, ids = read_yield(checkpoint)
    if runtime.cut_off_too_often(record):
        await _yield_cut_off(driver, record, runtime, answer)
        return
    texts = [_continued(outcome) for outcome in await runtime.outcomes(ids)]
    text = next((item for item in texts if item is not None), None)
    agent = await round_agent(driver._source(runtime), runtime)

    async def conclude(tx: TaskTx, current: Tree) -> Tree:
        if OwnedJson(current["state"]["checkpoint"]) != OwnedJson(checkpoint):
            raise _invalid()
        return await _conclude(driver, tx, current, answer, text, agent.after_run)

    await runtime.commit(conclude)


async def _conclude(
    driver: _Generation,
    tx: TaskTx,
    current: Tree,
    answer: int,
    text: str | None,
    after_run: bool,
) -> Tree:
    from .generation import RECEIPT_DOC, _seed
    from .generation_run_end import hold_run
    from .generation_yield import continue_run, take_continuation
    from .inbox import prepare_boundary, queue_modes
    from .round_settlement import Settlement, end_answered
    from .submissions import prepare_attempt, record_attempt

    cid = current["conversationId"]
    # Every read precedes the commit's first table write.
    yielded = await take_continuation(driver, tx, current, text)
    run = await _controlled(driver, tx, current)
    if yielded is not None:
        receipt = (await tx.doc(RECEIPT_DOC)).snapshot().thaw()
        if run is not None:
            del run["yield"]
        return await continue_run(
            driver, tx, current, yielded, _seed(receipt["request"])
        )
    held = await hold_run(tx, current, driver, after_run)
    retried = (
        None
        if driver.catalog is None
        else await prepare_attempt(tx._tx, cid, current["id"])
    )
    owns = held is None and await driver._run_of(tx, current)
    boundary = (
        await prepare_boundary(tx._tx, cid, queue_modes(driver.queue_modes))
        if owns and driver._consumes_inbox()
        else None
    )
    if run is not None:
        del run["yield"]
    if held is not None:
        held.apply(tx, answer, answer)
    elif owns:
        ending = Settlement("answer", answer, answer, 0)
        await end_answered(tx, cid, run, boundary, ending)
    if retried is not None:
        await record_attempt(tx._tx, cid, retried, answer=answer, end=held is None)
    return _completed(answer) if held is None else held.finish(answer)


def _completed(answer: int) -> Tree:
    outcome = {"status": "completed", "result": {"entryId": answer}}
    return {"status": "terminal", "outcome": outcome}


async def _yield_cut_off(
    driver: _Generation, record: Tree, runtime: TaskRuntime, answer: int
) -> None:
    """The run answered: at the restart limit it ends with that answer,
    without a boundary (Pi ``endAnsweredCutOff``)."""
    from .restart_policy import cut_off_count
    from .scheduler_reports import interrupted
    from .submissions import end_failed_run

    count = cut_off_count(record["restarts"])
    text = f"The generation was interrupted {count} in its yield phase"

    async def ended(tx: TaskTx, current: Tree) -> Tree:
        if OwnedJson(current["state"]["checkpoint"]) != OwnedJson(
            record["state"]["checkpoint"]
        ):
            raise _invalid()
        interrupted(tx, runtime, text, "restart_limit", record.get("restarts"))
        ending = await driver._failure(tx, current, policy=False)
        await end_failed_run(tx._tx, ending, "restart_limit", detail=text)
        return _completed(answer)

    await runtime.commit(ended)
