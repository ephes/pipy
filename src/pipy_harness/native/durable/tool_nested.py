"""Nested keyed tool calls of a running durable tool (DE24b).

Adapted from Pi durable 1.5.0 ``harness/tool.ts`` (pin ``f9a26365``:
``executeTool``, ``startNestedCall``, ``NestedCallDoc``, ``settle``). A
running tool calls another tool through ``ToolContext.nested_tools``. Each
call is its own ``pi.tool`` task (input ``kind: "nested"``) owned by the
calling task and admitted under its key in the caller's
``pi.tool.nested-call`` document family, in one commit. The caller's phase
host runs it while the caller holds the sequential slot; its settlement
writes the result into that document, never into the transcript. A key
already made returns that call (its stored result, or the running task
once it ends) when it names the same tool and arguments, and is refused
before any effect otherwise.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import inspect
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from pipy_harness.native.agent.content import ToolPartialResult
from pipy_harness.native.tools.base import NestedToolResult, ToolInfo

from .codec import OwnedJson
from .documents import DocFamily, define_doc_family
from .generation_tasks import TOOL_TASK, nested_key, nested_tool_input
from .pending_tools import input_namespace
from .phase_telemetry import replay
from .records import safe_integer
from .tool_hooks import copy_json
from .tool_output_values import bound_text, ending_text, project_tool_output
from .tool_progress_values import diagnostics
from .tool_values import read_native_tool_output

Tree = dict[str, Any]

# How often a waiting caller looks at its call's ``signal``.
_SIGNAL_POLL_SECONDS = 0.02

# Test seam (DE36a2): ``_execute_seam(stage, call_id)`` runs on the calling
# thread in ``execute``: ``lock`` before it takes the lock that checks the
# signal and schedules the call, ``scheduled`` after it left that lock.
_execute_seam: Callable[[str, str], None] | None = None
# Test seam (DE38b5): ``await _admission_seam(stage, call_id)`` runs on the
# phase loop in ``_call`` of a call that may admit: ``before`` its
# admission commit, ``after`` it (a new call is admitted, its admission
# not yet reported to the caller, its child not started).
_admission_seam: Callable[[str, str], Awaitable[None]] | None = None

NESTED_CALL_DOC: DocFamily[None, Tree] = define_doc_family(
    "pi.tool.nested-call",
    1,
    "task",
    lambda _: {},
    checkpoint_when=lambda _value, _ops, _info: False,
)


# The outcome result of a nested call that stored its result in its key
# document (``tool_execution``'s nested settlement).
NESTED_SETTLED = {"kind": "nested"}


class NestedCallRefused(ValueError):
    """A key reused for another call, or an unusable key or arguments."""


class NestedWaitCancelled(RuntimeError):
    """The call's ``signal`` stopped the wait; the call itself runs on, and
    its key returns its result (Pi ``executeTool`` with an aborted context,
    DE25d)."""


def explicit_key(key: object) -> str:
    """Pi ``checkKey``: explicit keys are path segments of the call ID that
    cannot collide with the default keys (positive integers)."""
    if not nested_key(key) or key == "__proto__":
        raise NestedCallRefused(f"Invalid nested call key: {key!r}")
    text = cast(str, key)
    if text.isascii() and text.isdigit() and text[0] != "0":
        raise NestedCallRefused(
            f"Invalid nested call key: {key!r} (positive integers are default keys)"
        )
    return text


def nested_result(row: Tree, saved: Tree, subject: Tree | None = None) -> Tree:
    """What the caller's document stores for a settled nested call: its task,
    its stored native output (the receipt's full fact) and what it acted on
    when its tool says so (``tool_subject``). A tool that arrived after the
    call was made (``pending_tools``) is described too: its name, when the
    call was made with another spelling, and whether its results are
    structured, which its caller could not know."""
    result = {"taskId": row["id"], "output": saved["nativeToolOutput"]}
    if subject is not None:
        result["subject"] = subject
    if input_namespace(row["input"]) is None:
        return result
    _, outcome = read_native_tool_output(saved["nativeToolOutput"])
    if (name := outcome.result.tool_name) != row["input"]["call"]["name"]:
        result["tool"] = name
    intent = saved["intent"]
    if intent is not None and intent["definition"]["output_schema"] is not None:
        result["structured"] = True
    return result


def returned(
    stored: Tree, call_id: str, arguments: Tree, duration_ms: float | None
) -> NestedToolResult:
    """A stored nested result as the calling tool receives it. A nested call's
    control (``terminate``) never reaches the caller (Pi ``nestedResult``)."""
    tree, outcome = read_native_tool_output(stored["output"])
    message = project_tool_output(tree, outcome)
    disposition, messages = _script_error(tree, message.is_error)
    limits = tree.get("limits")
    # Version 1 is a text within the bound, projected whole.
    bounded = (
        None
        if tree["version"] == 1
        else bound_text(outcome.result.content.value, limits)
    )
    notes = {
        item.code: item.message
        for item in reversed(diagnostics(tree.get("diagnostics", []), harness=True))
    }
    if bounded is not None and bounded.truncated:
        # A cut by native's own bound has no stored diagnostic.
        head = limits is not None and limits["retain"] == "head"
        notes.setdefault(
            "truncated", f"Output truncated to its {'beginning' if head else 'end'}"
        )
    return NestedToolResult(
        message.content.value,
        is_error=message.is_error,
        details=message.details,
        structured_content=message.structured_content,
        blocks=message.blocks,
        tool_call_id=call_id,
        arguments=arguments,
        duration_ms=stored.get("durationMs") if duration_ms is None else duration_ms,
        disposition=disposition,
        error_messages=messages,
        # Pi ``textOf``: the text without images (a result with blocks
        # stores their text joined), bounded as the model reads it.
        script_text=outcome.result.content.value
        if bounded is None
        else bounded.content,
        truncated=notes.get("truncated"),
        full_output=notes.get("full_output"),
        # Pi ``nestedResult.usage``: the call's own spend, already charged
        # under its name when it settled (DE38b4).
        usage=message.usage,
        subject=cast("Tree | None", copy_json(stored.get("subject"))),
        structured=stored.get("structured") is True,
    )


def _script_error(
    tree: Tree, is_error: bool
) -> tuple[Literal["ok", "error", "harness"], tuple[str, ...]]:
    """What a calling script learns of a stored result (DE37 decision 6):
    an error the Harness wrote (a call-phase rejection or argument refusal
    that stayed an error, a call it ended without a receipt, or an ending
    other than ``completed``) with its reason first, then its error
    diagnostics' messages (a rejection's own diagnostic among them), else
    an ordinary error with its error diagnostics' messages."""
    if not is_error:
        return "ok", ()
    errors = [
        item.message
        for item in diagnostics(tree.get("diagnostics", []), harness=True)
        if item.severity == "error"
    ]
    cause = tree.get("rejection") or tree.get("ended")
    if cause is not None:
        reason = cause["message"]
    elif tree.get("ending", "completed") != "completed":
        reason = ending_text(tree)
    else:
        return "error", tuple(errors)
    return "harness", (reason, *errors)


def fallback_result(call_id: str, name: str, outcome: Tree) -> NestedToolResult:
    """A nested call that ended without a stored result (Pi ``fallbackResult``)."""
    status = outcome.get("status")
    if status == "faulted":
        error = outcome.get("error", {})
        text = f"Tool {name} failed: {error.get('message', '')}"
    elif status == "orphaned":
        text = f"Tool {name} could not resume: {outcome.get('reason', '')}"
    else:
        text = f"Tool {name} ended without a result"
    return _harness_result(call_id, text)


def held_result(call_id: str, name: str) -> NestedToolResult:
    """A nested call that is held (blocked ``incompatible``) and cannot run."""
    return _harness_result(call_id, f"Tool {name} is held and cannot run")


def _harness_result(call_id: str, text: str) -> NestedToolResult:
    """An error without a stored output: its text is the reason (DE37b)."""
    return NestedToolResult(
        text,
        is_error=True,
        tool_call_id=call_id,
        disposition="harness",
        error_messages=(text,),
        script_text="",
    )


async def _settled_or_held(scheduler: Any, task_id: int, owner: Any) -> Tree:
    """Wait until the nested task is terminal or held (DE24b)."""
    from .tool_values import blocked_record

    def ready() -> Tree | None:
        scheduler._check(owner)
        with scheduler._guard:
            record = scheduler._index.get(task_id)
        if record is None and (record := scheduler._ended(task_id)) is None:
            raise ValueError(f"Task {task_id} does not exist")
        row = cast(Tree, record.to_tree())
        if row.get("owner") != owner.task_id:
            raise ValueError(f"Task {task_id} is not owned by task {owner.task_id}")
        if row["state"]["status"] == "terminal" or blocked_record(row):
            return row
        return None

    result: Tree = await scheduler._session._wait_for_commit(ready)
    return result


def _waited(
    future: concurrent.futures.Future[NestedToolResult],
    signal: threading.Event | None,
    call_id: str,
) -> NestedToolResult:
    """The call's result; its ``signal`` stops only this wait (``join``
    still waits for the call, DE25d)."""
    if signal is None:
        return future.result()
    while True:
        try:
            return future.result(timeout=_SIGNAL_POLL_SECONDS)
        except concurrent.futures.TimeoutError:
            # Since Python 3.11 the work's own ``TimeoutError`` is this one
            # too: a finished future returns or raises its own result
            # (DE36 decision 4).
            if future.done():
                return future.result()
            if signal.is_set():
                raise NestedWaitCancelled(f"Nested call {call_id}") from None


@dataclass(frozen=True, slots=True, eq=False)
class StartedToolCall:
    """A nested call started without waiting for it (Pi ``NestedToolCall``).
    ``task_id`` is what a park's ``on`` names."""

    task_id: int
    call_id: str
    _calls: DurableNestedCalls = field(repr=False)
    _key: str = field(repr=False)
    _name: str = field(repr=False)
    _arguments: Tree = field(repr=False)

    def result(self) -> NestedToolResult:
        """Its stored result, waiting while it still runs. Raises once the
        tool that asks returned; the call itself runs on."""
        return self._calls._result(self)


@dataclass(eq=False)
class DurableNestedCalls:
    """``NestedToolCalls`` of one durable tool invocation (Pi ``executeTool``).

    Called from the tool's worker thread; every commit and wait runs on the
    phase loop through the calling task's runtime, so it is gated like the
    caller's own commits. Default keys count this invocation's calls, so a
    rerun that calls in the same order reattaches to the calls it made.
    """

    runtime: Any
    loop: asyncio.AbstractEventLoop
    call_id: str
    callable: tuple[ToolInfo, ...]
    # The caller cannot rerun (its stored policy is not replay-safe), so its
    # calls are abandoned after a restart (Pi ``abandonOnRestart``, DE25d).
    abandon: bool = False
    # The tools the answered request's ``before_provider_request`` hooks
    # withheld: not callable, as the ordinary loop's eligibility (DE44ze).
    withheld: frozenset[str] = frozenset()
    # The caller slept before this run: a position may mean another call
    # (Pi ``defaultKey``).
    explicit: bool = False
    _sequence: int = 0
    _ended: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock)
    # Calls under way (Pi ``admissions``): the caller waits for them before
    # it stores its result, so it settles after every call it made (DE24c).
    _pending: list[concurrent.futures.Future[Any]] = field(default_factory=list)
    # Waits for the result of a started call: the caller's end stops them.
    _waits: set[concurrent.futures.Future[NestedToolResult]] = field(
        default_factory=set
    )

    def tools(self) -> tuple[ToolInfo, ...]:
        return self.callable

    def end(self) -> None:
        with self._lock:
            self._ended = True
            waits = list(self._waits)
        for wait in waits:
            wait.cancel()

    def stop(self, event: threading.Event) -> None:
        """Set ``event``, a call's ``signal``, under the lock ``execute``
        holds while it checks that signal and schedules the call: a call is
        either scheduled before the stop or admits nothing (DE36 decision
        4 (a))."""
        with self._lock:
            event.set()

    async def join(self) -> None:
        """Wait for the calls a thread of the tool still has under way."""
        self.end()
        with self._lock:
            pending = list(self._pending)
        if pending:
            await asyncio.gather(
                *(asyncio.wrap_future(future) for future in pending),
                return_exceptions=True,
            )

    def execute(
        self,
        tool_name: str,
        arguments: object,
        /,
        *,
        signal: threading.Event | None = None,
        on_update: Callable[[ToolPartialResult], None] | None = None,
        key: str | None = None,
        reattach: bool = False,
        admitted: Callable[[], None] | None = None,
        leaf: bool = False,
        waits: Callable[[int], None] | None = None,
        namespace: str | None = None,
    ) -> NestedToolResult:
        """Run ``tool_name`` as a nested call, or return the call made
        under ``key``. ``reattach``: only return a call made under ``key``,
        refusing (``NestedCallRefused``) in the admission's own commit when
        there is none, so nothing is admitted (DE36a: a replay never
        admits). ``admitted()`` is called once when the call's admission
        has passed: its commit landed or failed, or the call was refused or
        cancelled before one (DE36 decision 4 (c)). ``leaf``: a call whose
        tool makes no nested calls of its own (codemode's paid calls,
        DE38b5). Its admission commit admits nothing once ``signal`` is set,
        a call admitted while it was set never starts (DE38 decision 7),
        and its child runs beside the caller's other children: it never
        holds a thread waiting for descendants. Any other call handed over
        before the stop is admitted and ended by its caller (DE36 decision
        4), and its child runs after the caller's earlier ones (DE25e).
        ``waits(task_id)`` is called on the phase loop when the call has to
        wait for its child. ``namespace``: the tool may still arrive there
        (``pending_tools``)."""
        scheduled = False
        try:
            with self._lock:
                if self._ended:
                    raise RuntimeError(f"Tool call {self.call_id} has settled")
                chosen = self._chosen(key)
            owned = _owned_arguments(tool_name, arguments)
            call_id = f"{self.call_id}/{chosen}"
            seam = _execute_seam
            if seam is not None:
                seam("lock", call_id)
            with self._lock:
                if self._ended:
                    raise RuntimeError(f"Tool call {self.call_id} has settled")
                if signal is not None and signal.is_set():
                    # Already cancelled: nothing is admitted.
                    raise NestedWaitCancelled(f"Nested call {call_id}")
                future = asyncio.run_coroutine_threadsafe(
                    self._call(
                        tool_name,
                        owned,
                        chosen,
                        reattach,
                        admitted,
                        signal if leaf else None,
                        leaf,
                        waits,
                        namespace,
                    ),
                    self.loop,
                )
                scheduled = True
                self._pending.append(future)
        finally:
            if not scheduled and admitted is not None:
                admitted()
        if seam is not None:
            seam("scheduled", call_id)
        return _waited(future, signal, call_id)

    def parked(self, on: list[int], signal: threading.Event) -> bool:
        """Wait until each of the nested calls ``on`` sleeps or waits; ``False``
        once one of them ended or ``signal`` is set."""

        async def wait() -> bool:
            from .released_work import all_parked

            scheduler = self.runtime._scheduler
            found: bool = await scheduler._session._wait_for_commit(
                lambda: all_parked(scheduler, on)
            )
            return found

        with self._lock:
            self._live()
            future = asyncio.run_coroutine_threadsafe(wait(), self.loop)
            self._waits.add(cast(Any, future))
        try:
            while not signal.is_set():
                try:
                    return future.result(timeout=_SIGNAL_POLL_SECONDS)
                except concurrent.futures.TimeoutError:
                    continue
            return False
        except concurrent.futures.CancelledError:
            return False
        finally:
            future.cancel()
            with self._lock:
                self._waits.discard(cast(Any, future))

    def leave(self) -> None:
        """The tool is done waiting: its waits end, the calls themselves go on
        (it parks) or end with it."""
        with self._lock:
            pending = list(self._pending)
        for future in pending:
            future.cancel()

    def _chosen(self, key: str | None) -> str:
        """A call's key: the given one, else its position; under the lock."""
        if key is not None:
            return explicit_key(key)
        if self.explicit:
            raise NestedCallRefused(
                f"Tool call {self.call_id} needs explicit keys after a wake"
            )
        self._sequence += 1
        return str(self._sequence)

    def _live(self) -> None:
        if self._ended:
            raise RuntimeError(f"Tool call {self.call_id} has settled")

    def start(
        self, tool_name: str, arguments: object, /, *, key: str | None = None
    ) -> StartedToolCall:
        """Start ``tool_name`` as a nested call, or find the call made under
        ``key``, and return without waiting for it (Pi ``executeTool`` with
        ``wait: false``). It runs beside the tool and goes on while the tool is
        parked; one still live when the tool's call ends is aborted."""
        with self._lock:
            self._live()
            chosen = self._chosen(key)
        owned = _owned_arguments(tool_name, arguments)
        with self._lock:
            self._live()
            future = asyncio.run_coroutine_threadsafe(
                self._start(tool_name, owned, chosen), self.loop
            )
            self._pending.append(future)
        return StartedToolCall(
            future.result(), f"{self.call_id}/{chosen}", self, chosen, tool_name, owned
        )

    async def _start(self, name: str, arguments: Tree, key: str) -> int:
        from .released_work import start

        task_id, answer, _ = await self._admitted(name, arguments, key)
        if answer is None:
            runtime = self.runtime
            start(runtime._scheduler, runtime._invocation, task_id)
        return task_id

    def _result(self, call: StartedToolCall) -> NestedToolResult:
        async def wait() -> NestedToolResult:
            answer = await self._settled(call.task_id, call._key, call._name, True)
            if isinstance(answer, NestedToolResult):
                return answer
            arguments = cast(Tree, copy_json(call._arguments))
            return returned(answer, call.call_id, arguments, None)

        with self._lock:
            self._live()
            future = asyncio.run_coroutine_threadsafe(wait(), self.loop)
            self._waits.add(future)
        try:
            return future.result()
        except concurrent.futures.CancelledError:
            raise RuntimeError(f"Tool call {self.call_id} has settled") from None
        finally:
            with self._lock:
                self._waits.discard(future)

    async def _call(
        self,
        name: str,
        arguments: Tree,
        key: str,
        reattach: bool = False,
        admitted: Callable[[], None] | None = None,
        end: threading.Event | None = None,
        leaf: bool = False,
        waits: Callable[[int], None] | None = None,
        namespace: str | None = None,
    ) -> NestedToolResult:
        call_id = f"{self.call_id}/{key}"
        task_id, answer, replayed = await self._admitted(
            name, arguments, key, reattach, admitted, end, namespace
        )
        if replayed:
            # Pi ``pi.durable.replay``: answered from its stored result,
            # named only as a tool this caller may call (decision 10).
            known = any(info.name == name for info in self.callable)
            replay(self.runtime, name if known else None)
        if answer is None:
            # A stop that landed while the admission committed: the child
            # is admitted, never started, and its caller's closing commit
            # ends it, so no request is sent (review round 1).
            _not_stopped(end, call_id)
            if waits is not None:
                waits(task_id)
            answer = await self._settled(task_id, key, name, leaf)
        if isinstance(answer, NestedToolResult):
            return answer
        return returned(answer, call_id, cast(Tree, copy_json(arguments)), None)

    async def _admitted(
        self,
        name: str,
        arguments: Tree,
        key: str,
        reattach: bool = False,
        admitted: Callable[[], None] | None = None,
        end: threading.Event | None = None,
        namespace: str | None = None,
    ) -> tuple[int, Tree | NestedToolResult | None, bool]:
        """The call under ``key``, made now unless it was before: its task,
        its answer if the key has one, and whether that is a stored result."""
        runtime = self.runtime
        call_id = f"{self.call_id}/{key}"
        found: list[tuple[int, Tree | NestedToolResult | None]] = []
        replayed: list[bool] = []
        seam = _Seam(call_id, None if reattach else _admission_seam)

        async def admit(tx: Any, _current: Tree) -> None:
            raw = tx._tx
            document = await tx.doc(NESTED_CALL_DOC, key=key, seed=None)
            state = document.snapshot().thaw()
            existing = _pointer(state, call_id)
            if existing is not None:
                row = await _key_call(
                    raw, existing, runtime.task_id, key, call_id, name, arguments
                )
                stored = _key_result(state, existing, call_id, name)
                # A reattachment never schedules its child (review round
                # 11): a journaled call has settled or is held.
                answer = (
                    _answer(row, stored, call_id, name)
                    if stored is not None or reattach
                    else None
                )
                found.append((existing, answer))
                replayed[:] = [stored is not None]
                return None
            if reattach:
                raise NestedCallRefused(f"Nested call {call_id} was never made")
            _not_stopped(end, call_id)
            task_input = {
                "kind": "nested",
                "parent": runtime.task_id,
                "parentCallId": self.call_id,
                "key": key,
                "call": {"id": call_id, "name": name, "arguments": arguments},
                **({} if namespace is None else {"namespace": namespace}),
            }
            created = raw.create_task(
                TOOL_TASK,
                task_input,
                ownership={"kind": "task", "taskId": runtime.task_id},
                conversation_id=runtime.conversation_id,
                abandon_on_restart=self.abandon,
            )
            if inspect.isawaitable(created):
                created = await created
            document.update({"taskId": created})
            found.append((created, None))
            return None

        try:
            await seam("before")
            await runtime.commit(admit)
            if not replayed:
                await seam("after")
        finally:
            if admitted is not None:
                admitted()
        task_id, answer = found[0]
        return task_id, answer, bool(replayed and replayed[0])

    async def _settled(
        self, task_id: int, key: str, name: str, leaf: bool = False
    ) -> Tree | NestedToolResult:
        """Run the admitted call ``task_id`` and wait until it settles or is
        held: its stored result, or what its caller gets without one."""
        runtime = self.runtime
        scheduler, invocation = runtime._scheduler, runtime._invocation
        call_id = f"{self.call_id}/{key}"
        # Also of an ended call: its request is dropped at the next pass.
        scheduler._start_owned_drain(invocation, task_id, nested=True, beside=leaf)
        row = await _settled_or_held(scheduler, task_id, invocation)
        if row["state"]["status"] != "terminal":
            # A held call cannot run until its hold is resolved; its
            # caller gets an error instead of keeping the slot.
            return held_result(call_id, name)
        read: list[Tree | None] = []

        async def result(tx: Any, _current: Tree) -> None:
            document = await tx.doc(NESTED_CALL_DOC, key=key, seed=None)
            state = document.snapshot().thaw()
            if _pointer(state, call_id) != task_id:
                raise _refused(call_id)
            read.append(_key_result(state, task_id, call_id, name))

        await runtime.commit(result)
        return _answer(row, read[0], call_id, name)


@dataclass(frozen=True, slots=True)
class _Seam:
    """:data:`_admission_seam` for one call that may admit (none for a
    reattachment)."""

    call_id: str
    seam: Callable[[str, str], Awaitable[None]] | None

    async def __call__(self, stage: str) -> None:
        if self.seam is not None:
            await self.seam(stage, self.call_id)


def _not_stopped(end: threading.Event | None, call_id: str) -> None:
    """Refuse a leaf call whose caller stopped after it handed the call
    over: in the admission's own commit nothing is created, after it the
    admitted child is never started (DE38 decision 7), so no request is
    sent. A stop after the second check is one after the start: the child
    runs and sees its cancel."""
    if end is not None and end.is_set():
        raise NestedWaitCancelled(f"Nested call {call_id}")


def _owned_arguments(tool_name: object, arguments: object) -> Tree:
    """The call's arguments as strict durable JSON, refused before anything
    is admitted otherwise."""
    if type(tool_name) is not str or not tool_name:
        raise NestedCallRefused("A nested call names a tool")
    try:
        owned = copy_json(arguments)
        if type(owned) is not dict:
            raise NestedCallRefused("Nested call arguments must be an object")
        OwnedJson(owned)
    except (ValueError, TypeError, RecursionError, OverflowError) as error:
        raise NestedCallRefused(str(error)) from None
    return cast(Tree, owned)


def _answer(
    row: Tree, stored: Tree | None, call_id: str, name: str
) -> Tree | NestedToolResult:
    """What a key answers: its stored result, which settlement writes in
    the same commit as the child's terminal ``nested`` outcome (so a result
    beside any other row is refused, review round 14), or without one what
    ``_unstored`` says."""
    if stored is None:
        return _unstored(row, call_id, name)
    state = row["state"]
    if (
        state["status"] != "terminal"
        or state["outcome"].get("result") != NESTED_SETTLED
    ):
        raise NestedCallRefused(
            f"Nested call {call_id} holds a result it never settled with"
        )
    return _timed(row, stored)


def _timed(row: Tree, stored: Tree) -> Tree:
    """The stored result with how long the call took, from its first run to its
    end, waits at gates and sleeps included (Pi ``durationMs``)."""
    if "startedAt" not in row or "endedAt" not in row:
        return stored
    return {**stored, "durationMs": max(0, row["endedAt"] - row["startedAt"])}


def _unstored(row: Tree, call_id: str, name: str) -> NestedToolResult:
    """A reattached call without a stored result, as its row says: ended
    without one, or held. A child still to run, or one whose outcome says
    its result was stored (settlement writes both at once), is refused
    (DE36a review rounds 11 and 13)."""
    from .tool_values import blocked_record

    if row["state"]["status"] == "terminal":
        outcome = row["state"]["outcome"]
        if outcome.get("result") == NESTED_SETTLED:
            raise NestedCallRefused(f"Nested call {call_id} lost its stored result")
        return fallback_result(call_id, name, outcome)
    if blocked_record(row):
        return held_result(call_id, name)
    raise NestedCallRefused(f"Nested call {call_id} has not settled")


async def admitted_call(
    tx: Any, key: str, call_id: str, *, settled: bool = True
) -> Tree | None:
    """The call ``call_id`` admitted under ``key`` below the task of ``tx``
    (a ``TaskTx``), or ``None`` when the key was never admitted: ``taskId``,
    ``endedAt`` (``None`` while it lives)
    and the ``name`` and ``arguments`` it was admitted with (both ``None``
    when the key does not hold this call, see ``_key_call``, or, when
    ``settled``, cannot answer, see ``_answer``). Reads only (Pi
    ``earlier``'s ``NestedCallDoc`` and task input). A replayed key
    (DE36a) must answer at once; a held call's key (DE36b's release,
    ``settled=False``) may name a call that still runs."""
    stored = await tx.peek_doc(NESTED_CALL_DOC, key=key)
    state = None if stored is None else stored.thaw()
    try:
        task_id = None if state is None else _pointer(state, call_id)
    except NestedCallRefused:
        return {"taskId": None, "name": None, "arguments": None}
    if task_id is None:
        return None
    try:
        row = await _key_call(tx._tx, task_id, tx._task_id, key, call_id, None, None)
        name = row["input"]["call"]["name"]
        # The read decides whether the key can answer at all, so a guest
        # that finishes before the reattachment still diverges (review
        # rounds 13 and 14).
        if settled:
            _answer(
                row,
                _key_result(cast(Tree, state), task_id, call_id, name),
                call_id,
                name,
            )
    except NestedCallRefused:
        return {"taskId": task_id, "name": None, "arguments": None}
    call = row["input"]["call"]
    ended = row["state"]["status"] == "terminal"
    return {
        "taskId": task_id,
        "name": call["name"],
        "arguments": copy_json(call["arguments"]),
        # A record without a time ended before any that has one.
        "endedAt": row.get("endedAt", 0) if ended else None,
    }


async def listed_call(
    tx: Any, key: str, call_id: str
) -> tuple[str, Tree, NestedToolResult | None] | None:
    """The call ``call_id`` admitted under ``key`` below the task of ``tx``,
    for a caller that lists what it made without running again: its name,
    its arguments and its stored result (``None`` when it has none), or
    ``None`` when the key holds no such call. Reads only."""
    stored = await tx.peek_doc(NESTED_CALL_DOC, key=key)
    if stored is None:
        return None
    state = stored.thaw()
    try:
        task_id = _pointer(state, call_id)
        if task_id is None:
            return None
        row = await _key_call(tx._tx, task_id, tx._task_id, key, call_id, None, None)
        call = row["input"]["call"]
        result = _key_result(cast(Tree, state), task_id, call_id, call["name"])
    except NestedCallRefused:
        return None
    arguments = cast(Tree, copy_json(call["arguments"]))
    if result is None:
        return call["name"], arguments, None
    result = _timed(row, result)
    return call["name"], arguments, returned(result, call_id, arguments, None)


# One check of a key document for the replay's read, the admission (and so
# the reattachment) and the read after a wait (DE36a review rounds 8 to 11):
# a sibling, another caller's call, another task or a malformed document or
# result is no admitted call.


def _refused(call_id: str) -> NestedCallRefused:
    return NestedCallRefused(
        f"Nested call {call_id} was already made with another tool or other arguments"
    )


def _pointer(state: object, call_id: str) -> int | None:
    """The task a key document ``state`` names, ``None`` when it names none."""
    if type(state) is not dict:
        raise _refused(call_id)
    task_id = state.get("taskId")
    if task_id is None:
        return None
    try:
        return safe_integer(task_id)
    except ValueError:
        raise _refused(call_id) from None


async def _key_call(
    raw: Any,
    task_id: int,
    owner: int,
    key: str,
    call_id: str,
    name: str | None,
    arguments: Tree | None,
) -> Tree:
    """The row of ``task_id``, refused unless it is the nested ``pi.tool``
    call ``call_id`` that ``owner`` made under ``key`` (the scheduler's
    ``nested_child``, an input ``nested_tool_input`` accepts), with
    ``name`` and ``arguments`` when given."""
    from .tool_graph import nested_child

    record = await raw.task(task_id)
    row = None if record is None else cast(Tree, record.to_tree())
    if row is None or not nested_child(row, owner):
        raise _refused(call_id)
    try:
        found = nested_tool_input(row["input"])
    except ValueError:
        raise _refused(call_id) from None
    call = cast(Tree, found["call"])
    if (
        found["key"] != key
        or call["id"] != call_id
        or (name is not None and call["name"] != name)
        or (
            arguments is not None
            and OwnedJson(call["arguments"]) != OwnedJson(arguments)
        )
    ):
        raise _refused(call_id)
    return row


def _key_result(state: Tree, task_id: int, call_id: str, name: str) -> Tree | None:
    """The result a key document stores, ``None`` when it has no ``result``
    field; refused unless it is a ``nested_result`` of ``task_id``
    (an object output) for the call ``call_id`` of ``name``."""
    if "result" not in state:
        return None
    stored = state["result"]
    try:
        if (
            type(stored) is not dict
            or stored.keys() - {"subject", "tool", "structured"} != {"taskId", "output"}
            or type(stored.get("subject", {})) is not dict
            or type(stored.get("tool", name)) is not str
            or stored.get("structured", True) is not True
            or type(stored["taskId"]) is not int
            or stored["taskId"] != task_id
            or type(stored["output"]) is not dict
        ):
            raise ValueError("not a nested result")
        _tree, outcome = read_native_tool_output(stored["output"])
    except ValueError:
        raise _refused(call_id) from None
    if (
        outcome.result.provider_correlation_id != call_id
        or outcome.result.tool_name != stored.get("tool", name)
    ):
        raise _refused(call_id)
    return cast(Tree, stored)


def _replay(row: Tree) -> object:
    """The replay policy a tool task's intent stored, if it has one."""
    intent = row["state"].get("checkpoint", {}).get("intent")
    return intent["definition"]["replay"] if type(intent) is dict else None


async def end_nested(
    tx: Any,
    caller: Tree,
    *,
    restart: bool,
    settling: bool = False,
    keep_slept: bool = False,
) -> bool:
    """End the live nested calls below ``caller`` before it settles (DE24c).

    Pi ``settle`` aborts every live nested call its task owns, also those an
    earlier attempt made and a rerun never made again, and a caller that
    cannot rerun flags its calls ``abandonOnRestart``, so a restart marks
    them with reason ``restart``. Native ends them in the caller's commit,
    deepest first, with the tool abort handler's terminal state (their
    stored result, if any, goes to their caller's document). ``restart``:
    the caller ends after a restart, so the calls of a caller whose stored
    policy is not replay-safe are abandoned (``abortReason: "restart"``).
    Returns ``False``, ending nothing, when ``caller`` owns other work (when
    ``settling``, other live work: ended work may stay below a settled call,
    but not below an interrupted one). ``keep_slept`` leaves the calls that
    sleep or slept, with all below them, to the caller's settlement, which
    lets them clean up (``released_work.end_left_behind``).
    """
    from .released_work import slept
    from .scheduler import TaskTx, _state, _tasks
    from .tool_abort import settle_aborted_tool
    from .tool_graph import nested_child

    raw = tx._tx
    rows = {row["id"]: row for row in await _tasks(raw)}
    rows.update(
        (record.id, cast(Tree, record.to_tree())) for record in raw.staged_tasks()
    )
    if any(
        row.get("owner") == caller["id"]
        and not nested_child(row, caller["id"])
        and not (settling and row["state"]["status"] == "terminal")
        for row in rows.values()
    ):
        return False
    ended: list[Tree] = []

    def kept(row: Tree) -> bool:
        return slept(row) or any(
            kept(each) for each in rows.values() if nested_child(each, row["id"])
        )

    async def below(owner: Tree) -> None:
        for row in sorted(rows.values(), key=lambda row: cast(int, row["id"])):
            if not nested_child(row, owner["id"]):
                continue
            if keep_slept and row["state"]["status"] != "terminal" and kept(row):
                continue
            await below(row)
            if row["state"]["status"] == "terminal":
                continue
            marked = {**row, "abortRequested": True}
            marked.pop("restarts", None)
            if restart and _replay(owner) != "safe":
                marked["abortReason"] = "restart"
            else:
                marked.pop("abortReason", None)
            state = await settle_aborted_tool(
                TaskTx(raw, row["conversationId"], row["id"]), marked
            )
            ended.append(_state(marked, state))

    await below(caller)
    # Every state is built before the first write, so a refusal leaves none.
    for row in ended:
        raw.set_task(row)
    return True


def bound(
    runtime: Any,
    call_id: str,
    callable: tuple[ToolInfo, ...],
    *,
    abandon: bool,
    withheld: frozenset[str] = frozenset(),
    explicit: bool = False,
) -> DurableNestedCalls:
    return DurableNestedCalls(
        runtime,
        runtime._scheduler._loop,
        call_id,
        tuple(info for info in callable if info.name not in withheld),
        abandon,
        withheld,
        explicit,
    )
