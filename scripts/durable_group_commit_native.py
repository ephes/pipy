"""DE45f: the pipy D1 side of the group-commit conc probe (one run, one process).

``python -I scripts/durable_group_commit_native.py WORKLOAD N DELAY_MS BACKEND``
prints one JSON object. It imports ``pipy_harness`` from this checkout's
``src`` only. One Session over Memory or local SQLite (WAL, ``synchronous``
NORMAL, as Pi's node SQLite), one TaskScheduler, the ordinary generation and
tool tasks, a provider fake that answers turn 0 with one or three tool calls
and streams its final answer in 16-character chunks, and N independent
ownerless conversations, each admitting one input at once. A storage wrapper
sleeps ``DELAY_MS`` before every storage call (commit or read) and records the
call intervals and batch sizes. The Session line is unmodified; the probe only
records, per line ticket, when it entered the queue and when it was granted,
and names the run (conversation) whose job it is.
"""

from __future__ import annotations

import contextvars
import json
import os
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ANSWER = "probe answer streamed in chunks of sixteen characters."
CHUNK = 16
READS = (
    "conversation",
    "scan_conversations",
    "entry",
    "find_latest_head_marker",
    "scan_entries",
    "task",
    "scan_tasks",
    "submission",
    "scan_submissions",
    "submission_by_request",
    "find_document",
    "document",
    "scan_documents",
)
# Tickets a reservation pass entered before it knew its conversation.
RESERVING: contextvars.ContextVar[list[list[Any]] | None] = contextvars.ContextVar(
    "de45f_reserving", default=None
)
RUN: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "de45f_run", default=None
)


def _src() -> Path:
    return Path(__file__).resolve().parents[1] / "src"


def use_checkout_src() -> None:
    root = _src().resolve()
    sys.path.insert(0, str(root))
    import pipy_harness

    found = Path(pipy_harness.__file__).resolve()
    if not found.is_relative_to(root):
        raise RuntimeError(f"pipy_harness imported from {found}, not {root}")


def union(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for start, end in sorted(intervals):
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def length(intervals: list[tuple[float, float]]) -> float:
    return sum(end - start for start, end in intervals)


def intersect(
    a: list[tuple[float, float]], b: list[tuple[float, float]]
) -> list[tuple[float, float]]:
    """Both arguments are merged (sorted, disjoint)."""
    out, i, j = [], 0, 0
    while i < len(a) and j < len(b):
        start, end = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if start < end:
            out.append((start, end))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return out


class Probe:
    """Storage calls and line tickets of the measured phase."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.measuring = False
        self.commits = 0
        self.reads = 0
        self.batches: list[int] = []
        self.storage: list[tuple[float, float]] = []
        self.seqs: list[int] = []
        # Timing records [run, entered, granted]; ``waiting`` finds the record
        # of a queued ticket by id only until its grant, so neither a reused
        # id nor a retained ticket (and the tasks it holds) can distort them.
        self.records: list[list[Any]] = []
        self.waiting: dict[int, list[Any]] = {}

    def call(self, start: float, end: float, batch: int | None) -> None:
        if not self.measuring:
            return
        with self.lock:
            self.storage.append((start, end))
            if batch is None:
                self.reads += 1
            else:
                self.commits += 1
                self.batches.append(batch)


def wrap_storage(raw: Any, delay_s: float, probe: Probe) -> Any:
    """Delay and record each storage call of ``raw`` in place."""

    commit = raw.commit

    def delayed_commit(batches: Any, receive: Any) -> Any:
        start = time.perf_counter()
        if delay_s:
            time.sleep(delay_s)

        def received(index: int, seq: int) -> None:
            with probe.lock:
                probe.seqs.append(seq)
            receive(index, seq)

        try:
            return commit(batches, received)
        finally:
            probe.call(start, time.perf_counter(), len(batches))

    def delayed(read: Any) -> Any:
        def call(*args: Any, **kwargs: Any) -> Any:
            start = time.perf_counter()
            if delay_s:
                time.sleep(delay_s)
            try:
                return read(*args, **kwargs)
            finally:
                probe.call(start, time.perf_counter(), None)

        return call

    raw.commit = delayed_commit
    for name in READS:
        setattr(raw, name, delayed(getattr(raw, name)))
    return raw


def stored_record(storage: Any, entry_id: int) -> Any:
    """An entry as Storage holds it: the record and its commit seq
    (``EntryLookup``, compared by the native record equality)."""
    found = storage.entry(entry_id)
    if found is None:
        raise AssertionError(f"entry {entry_id} not stored")
    return found


def unwrap_storage(raw: Any) -> None:
    """Drop the delays: correctness readbacks are not part of the workload."""
    for name in ("commit", *READS):
        vars(raw).pop(name, None)


def instrument_line(probe: Probe) -> None:  # noqa: C901
    """Record each line ticket's queue entry and grant, by run (measuring only)."""
    from pipy_harness.native.durable import scheduler as scheduler_module
    from pipy_harness.native.durable import session as session_module

    lifecycle = session_module.SessionLifecycle
    enter, grant = lifecycle._line_enter, lifecycle._grant

    def line_enter(self: Any, ticket: Any) -> None:
        if probe.measuring:
            record = [RUN.get(), time.perf_counter(), None]
            probe.records.append(record)
            probe.waiting[id(ticket)] = record
            reserving = RESERVING.get()
            if record[0] is None and reserving is not None:
                reserving.append(record)
        return enter(self, ticket)

    def grant_next(self: Any) -> Any:
        ticket = grant(self)
        if ticket is not None:
            found = probe.waiting.pop(id(ticket), None)
            if found is not None and found[2] is None:
                found[2] = time.perf_counter()
        return ticket

    lifecycle._line_enter = line_enter  # type: ignore[method-assign]
    lifecycle._grant = grant_next  # type: ignore[method-assign]

    execute = scheduler_module.TaskScheduler._execute

    async def execute_as_run(self: Any, invocation: Any) -> None:
        token = RUN.set(invocation.conversation_id)
        try:
            await execute(self, invocation)
        finally:
            RUN.reset(token)

    scheduler_module.TaskScheduler._execute = execute_as_run  # type: ignore[method-assign]

    reserve = scheduler_module.TaskScheduler._reserve

    async def reserve_for_run(self: Any, *args: Any, **kwargs: Any) -> Any:
        # A reservation's line wait is on the path of the run it selects.
        entered: list[list[Any]] = []
        token = RESERVING.set(entered)
        try:
            selected = await reserve(self, *args, **kwargs)
        finally:
            RESERVING.reset(token)
        if selected is not None:
            for record in entered:
                record[0] = selected.conversation_id
        return selected

    scheduler_module.TaskScheduler._reserve = reserve_for_run  # type: ignore[method-assign]


def run(  # noqa: C901
    workload: str, conversations: int, delay_ms: float, backend: str
) -> dict[str, Any]:
    t0 = time.perf_counter()
    from pipy_harness.models import HarnessStatus
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import AgentUserMessage
    from pipy_harness.native.agent.request import snapshot_provider_request
    from pipy_harness.native.catalog import NativeModelSpec
    from pipy_harness.native.durable import generation as generation_module
    from pipy_harness.native.durable.canonical_codec import encode_canonical
    from pipy_harness.native.durable.generation import define_generation, message_entry
    from pipy_harness.native.durable.memory import MemoryStorage
    from pipy_harness.native.durable.scheduler import TaskScheduler
    from pipy_harness.native.durable.session_core import CommitCallback, Session
    from pipy_harness.native.durable.sqlite import open_sqlite_storage
    from pipy_harness.native.durable.storage import ConversationQuery, EntryQuery
    from pipy_harness.native.durable.tool_execution import (
        ToolRegistration,
        define_tool_task,
    )
    from pipy_harness.native.models import (
        ProviderRequest,
        ProviderResult,
        ProviderToolCall,
    )
    from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

    imported = time.perf_counter()
    tools = {"one-tool": 1, "three-tools": 3}[workload]
    probe = Probe()
    instrument_line(probe)
    invocations = 0
    invocation_lock = threading.Lock()

    class ProbeTool:
        def __init__(self, name: str) -> None:
            self.definition = ToolDefinition(
                name,
                "probe tool",
                {"type": "object", "properties": {"text": {"type": "string"}}},
            )

        def prepare_arguments(self, raw: Any) -> Any:
            return raw

        def invoke(self, request: Any, context: Any) -> Any:
            nonlocal invocations
            with invocation_lock:
                invocations += 1
            return ToolExecutionResult(
                request.tool_request_id,
                "ok",
                provider_correlation_id=request.provider_correlation_id,
            )

    class Provider:
        supports_tool_calls = True
        name, model_id = "openai", "gpt-test"

        def complete(self, request: Any, **kwargs: Any) -> Any:
            now = datetime.now(UTC)
            if request.provider_turn_index == 0:
                calls = tuple(
                    ProviderToolCall(f"call-{i}", f"probe_{i}", '{"text":"x"}')
                    for i in range(tools)
                )
                return ProviderResult(
                    HarnessStatus.SUCCEEDED,
                    self.name,
                    self.model_id,
                    now,
                    now,
                    None,
                    tool_calls=calls,
                )
            sink = kwargs.get("stream_sink")
            for i in range(0, len(ANSWER), CHUNK):
                if sink is not None:
                    sink(ANSWER[i : i + CHUNK])
            return ProviderResult(
                HarnessStatus.SUCCEEDED, self.name, self.model_id, now, now, ANSWER
            )

    provider = Provider()
    generation_module.reconstruct_provider = lambda *a, **kw: provider  # type: ignore[assignment]
    result: dict[str, Any]
    with tempfile.TemporaryDirectory(prefix="pipy-de45f-native-") as tmp:
        root = Path(tmp)
        os.chmod(root, 0o700)
        for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
            os.environ[name] = str(root / name.lower())
        path = root / "probe.sqlite"
        raw = (
            MemoryStorage()
            if backend == "memory"
            else open_sqlite_storage(str(path), mode="create", durability="normal")
        )
        session = Session(wrap_storage(raw, delay_ms / 1000, probe))
        ports = [ProbeTool(f"probe_{i}") for i in range(tools)]
        tool = define_tool_task(
            {
                p.definition.name: ToolRegistration(p, "fixture", "1", "safe")
                for p in ports
            },
            workspace_root=root,
        )
        generation = define_generation(
            NativeModelSpec("openai", "gpt-test", "Test", "openai-completions"),
            auth_path=root / "auth.json",
            env={},
            runtime_api_key="fixture-key",
        )
        snapshot = encode_canonical(
            snapshot_provider_request(
                ProviderRequest(
                    "system",
                    "go",
                    "openai",
                    "gpt-test",
                    root,
                    available_tools=tuple(p.definition for p in ports),
                )
            )
        )
        ended: dict[int, float] = {}
        durable_at_end: dict[int, int] = {}
        events: dict[int, threading.Event] = {}

        def observe(publication: Any) -> None:
            for change in publication.changes:
                if not hasattr(change, "to_tree"):
                    continue
                value = change.to_tree()
                if value["type"] != "task":
                    continue
                task = value["value"]
                if task["state"]["status"] != "terminal" or task["id"] in ended:
                    continue
                with probe.lock:
                    durable_at_end[task["id"]] = probe.seqs[-1] if probe.seqs else 0
                ended[task["id"]] = time.perf_counter()
                event = events.get(task["id"])
                if event is not None:
                    event.set()

        session.observe_commits(CommitCallback(observe))
        scheduler = TaskScheduler(session, [generation, tool])
        scheduler.open()
        scheduler.resume()

        def create() -> int:
            return session.commit(
                lambda tx: tx.create_conversation({"kind": "ownerless"})
            ).id

        def submit(cid: int) -> tuple[int, float]:
            RUN.set(cid)
            start = time.perf_counter()

            def change(tx: Any) -> int:
                tx.append_entry(
                    cid, message_entry(AgentUserMessage(ProductContent("go")))
                )
                return tx.create_task(
                    generation,
                    snapshot,
                    ownership={"kind": "conversation"},
                    conversation_id=cid,
                )

            task_id = session.commit(change)
            return task_id, start

        def interaction(cid: int, out: dict[int, Any]) -> None:
            event = threading.Event()
            # The event exists before the task can end: registered by conversation first.
            pending[cid] = event
            task_id, start = submit(cid)
            out[cid] = (task_id, start)

        pending: dict[int, threading.Event] = {}

        def run_all(cids: list[int]) -> dict[int, Any]:
            out: dict[int, Any] = {}
            # Task ids are minted inside the commit, so the observer matches by id
            # once known; a terminal publication before that is caught by a scan.
            threads = [
                threading.Thread(target=interaction, args=(c, out)) for c in cids
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            for cid, (task_id, _start) in out.items():
                events[task_id] = pending[cid]
                # A run that ended before its event was known.
                if task_id in ended:
                    pending[cid].set()
            for cid in cids:
                if not pending[cid].wait(300):
                    raise RuntimeError(f"run of conversation {cid} did not end")
            return out

        try:
            warm = create()
            run_all([warm])
            cids = [create() for _ in range(conversations)]
            cold = time.perf_counter()
            invocations = 0
            ended.clear()
            probe.measuring = True
            begin = time.perf_counter()
            out = run_all(cids)
            end = max(ended[task_id] for task_id, _ in out.values())
            probe.measuring = False
            # Correctness first.
            tool_results = answers = 0
            observed: dict[int, list[Any]] = {}
            unwrap_storage(raw)
            for cid in cids:
                items = sorted(
                    session.commit(
                        lambda tx, c=cid: tx.scan_entries(
                            EntryQuery({"conversationId": c}), 100
                        )
                    ).items,
                    key=lambda e: e.id,
                )
                kinds = [e.to_tree()["kind"] for e in items]
                if backend == "sqlite":
                    observed[cid] = [stored_record(raw, e.id) for e in items]
                tool_results += kinds.count("pi.tool-result")
                if kinds and kinds[-1] == "pi.assistant":
                    answers += 1
                last = raw.entry(items[-1].id)
                task_id = out[cid][0]
                if last is None or last.commit_seq > durable_at_end[task_id]:
                    raise AssertionError("a run ended before its last entry was stored")
                text = json.dumps(items[-1].to_tree())
                if ANSWER.encode().hex() not in text:
                    raise AssertionError(("final answer missing", kinds, text[:600]))
            if (
                invocations != conversations * tools
                or tool_results != conversations * tools
            ):
                raise AssertionError((invocations, tool_results))
            if answers != conversations:
                raise AssertionError(("answers", answers))
            seqs = probe.seqs
            if any(b <= a for a, b in zip(seqs, seqs[1:], strict=False)):
                raise AssertionError("seqs not increasing")
            storage = union([(a - begin, b - begin) for a, b in probe.storage])
            latencies = [ended[t] - s for t, s in out.values()]
            per_run: dict[int | None, list[tuple[float, float]]] = {}
            unattributed = 0
            waits = 0
            for owner, entered, granted in probe.records:
                if granted is None:
                    granted = entered
                if owner is None:
                    unattributed += 1
                    continue
                waits += 1
                per_run.setdefault(owner, []).append((entered - begin, granted - begin))
            line_wait = 0.0
            storage_wait = 0.0
            for owner, spans in per_run.items():
                merged = union(spans)
                line_wait += length(merged)
                storage_wait += length(intersect(merged, storage))
            elapsed_runs = sum(latencies)
            result = {
                "engine_side": "pipy",
                "workload": workload,
                "conversations": conversations,
                "delay_ms": delay_ms,
                "backend": backend,
                "import_s": imported - t0,
                "cold_s": cold - imported,
                "elapsed_s": end - begin,
                "run_latency_s": latencies,
                "completed_runs": len(latencies),
                "invocations": invocations,
                "tool_results": tool_results,
                "answers": answers,
                "storage_calls": {"commit": probe.commits, "read": probe.reads},
                "batch_sizes": probe.batches,
                "commits": sum(probe.batches),
                "storage_time_s": length(storage),
                "line_tickets": waits,
                "line_tickets_unattributed": unattributed,
                "line_wait_s": line_wait,
                "storage_line_wait_s": storage_wait,
                "run_time_s": elapsed_runs,
                "seqs_received": len(seqs),
            }
        finally:
            session.close(timeout=60)
        if backend == "sqlite":
            # Stored-prefix recovery: the reopened file holds every measured
            # entry, each at a seq the run received before its wait ended.
            reopened = open_sqlite_storage(str(path), mode="open")
            try:
                page = reopened.scan_conversations(ConversationQuery({}), 1000)
                result["reopened_conversations"] = len(page.items)
                for cid, entries in observed.items():
                    stored = reopened.scan_entries(
                        EntryQuery({"conversationId": cid}), 100
                    ).items
                    again = [
                        stored_record(reopened, e.id)
                        for e in sorted(stored, key=lambda e: e.id)
                    ]
                    # The full records and their exact seqs survive reopen.
                    if again != entries:
                        raise AssertionError("reopened entries differ")
                    task_id = out[cid][0]
                    if any(
                        found.commit_seq > durable_at_end[task_id] for found in again
                    ):
                        raise AssertionError("an entry stored after its run ended")
                result["reopened_entries"] = sum(len(v) for v in observed.values())
            finally:
                reopened.close()
            if result["reopened_conversations"] != conversations + 1:
                raise AssertionError("stored prefix lost conversations")
    return result


def main(argv: list[str]) -> int:
    workload, count, delay, backend = argv
    use_checkout_src()
    print(json.dumps(run(workload, int(count), float(delay), backend)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
