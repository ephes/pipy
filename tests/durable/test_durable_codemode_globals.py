"""DE38a1: declared host globals of the durable ``codemode`` tool.

Pi durable 1.5.0 (pin ``f9a26365``) ``src/codemode/codemode.ts``
(``CodemodeGlobal``, ``CodemodeToolOptions.globals``, ``execute``,
``launch``, ``callGlobal``, ``pump``, ``onCall``) and
``test/codemode.test.ts``: the start pins each global's declaration
(``{name, spread}``), never its executor; a live call runs the host's
executor and journals the global's name, arguments and outcome before the
result is delivered; a replay answers a journaled call from the journal
without calling any executor, and a new call after the catch-up runs the
executor the host has now. Memory and SQLite through an in-process rerun;
SQLite reopened after a SIGKILL between a global's journal commit and its
delivery, and after a SIGKILL inside the executor before its journal
commit. See ``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38a1).
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from test_durable_codemode_replay import (
    Cut,
    backend_fixture,
    counter_clock,
    delivered,
    edit,
    entries_after,
    never,
    output_of,
    rig_fixture,
    stored_docs,
)
from test_durable_codemode_tool import (
    GITHUB,
    TESTS_DIR,
    Echo,
    NoWorker,
    codemode_result,
    needs_runtime,
    nested_keys,
    runs,
    runtime_paths,
    tool_of,
    tool_rows,
)
from test_durable_tool_search import DONE, Host, call
from test_tool_boundaries import isolated

from pipy_harness.native.codemode.host_globals import (
    NO_ARGUMENT,
    CodemodeGlobal,
    GlobalCall,
)
from pipy_harness.native.codemode.outcome import ScriptLimits
from pipy_harness.native.codemode.source import parse_codemode_source
from pipy_harness.native.durable import codemode_journal
from pipy_harness.native.durable.codemode_discovery import discovery_record
from pipy_harness.native.durable.codemode_docs import (
    CODEMODE_MODULE_VERSION,
    GLOBALS,
    JOURNAL_DOC,
    RUN_DOC,
    result_text,
)
from pipy_harness.native.durable.codemode_journal import (
    DIVERGED,
    CodemodeCall,
    CodemodeCallSetup,
)
from pipy_harness.native.durable.codemode_tool import (
    CODEMODE_TOOL,
    CODEMODE_TOOL_NAME,
    CodemodeToolOptions,
    DurableCodemodeTool,
    codemode_extension,
)
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.tools.base import ToolExecutionResult

__all__ = ["backend_fixture", "rig_fixture"]


# -- executors with independently observed effects ------------------------------------


def calls_of(root: Path, name: str) -> list[str]:
    """Each executor call, as it was recorded (a file: a killed process
    keeps what it wrote)."""
    path = Path(root) / f"{name}.calls"
    return path.read_text().splitlines() if path.exists() else []


def _record(root: Path, name: str, args: Any) -> int:
    with open(Path(root) / f"{name}.calls", "a") as out:
        out.write(("ABSENT" if args is NO_ARGUMENT else json.dumps(args)) + "\n")
    return len(calls_of(root, name))


def counter(
    root: Path,
    name: str = "next",
    *,
    offset: int = 0,
    log: str | None = None,
    spread: bool = False,
    inside: Callable[[GlobalCall], None] | None = None,
) -> CodemodeGlobal:
    """Pi's ``next``: each call returns ``offset`` plus its count; ``log``
    names the file its calls go to (default: ``name``), so a replacement
    executor counts apart."""

    def execute(args: Any, call: GlobalCall) -> Any:
        count = _record(root, log or name, args)
        if inside is not None:
            inside(call)
        return offset + count

    return CodemodeGlobal(name, execute, spread=spread)


def echoing(root: Path, name: str, *, spread: bool = False) -> CodemodeGlobal:
    """Returns what it was given, ``ABSENT`` for an omitted argument;
    ``"boom"`` raises, ``"nan"`` returns a value that is not JSON."""

    def execute(args: Any, call: GlobalCall) -> Any:
        _record(root, name, args)
        if args == "boom":
            raise RuntimeError("the lookup failed")
        if args == "nan":
            return float("nan")
        return "ABSENT" if args is NO_ARGUMENT else args

    return CodemodeGlobal(name, execute, spread=spread)


# -- an in-process rerun ---------------------------------------------------------------


@dataclass
class GlobalAttempts:
    """The codemode tool port with an in-process rerun: a first attempt
    with ``first`` cut where ``cut(event, value)`` says (or where an
    executor calls :meth:`cut_now`), ``between(api)``, then the rerun with
    ``rerun`` (default: ``first``)."""

    root: Path
    cut: Callable[[str, Any], bool]
    first: Sequence[CodemodeGlobal]
    rerun: Sequence[CodemodeGlobal] | None = None
    between: Callable[[Any], None] | None = None
    events: list[tuple[str, str, Any]] = field(default_factory=list)
    phase: str = "first"
    current: CodemodeCall | None = None
    first_cut: bool = False
    first_stored: dict[str, Any] | None = None
    definition: Any = CODEMODE_TOOL

    def observe(self, event: str, value: Any) -> None:
        self.events.append((self.phase, event, value))
        if self.phase == "first" and not self.first_cut and self.cut(event, value):
            self._cut()

    def _cut(self) -> None:
        assert self.current is not None
        self.first_cut = True
        self.current._setup.cancel.set()
        self.current._fail(Cut())

    def cut_now(self) -> None:
        """Cut the first attempt from an executor's thread: on the
        attempt's loop, as every cut is."""
        current = self.current
        assert current is not None and current._loop is not None
        current._loop.call_soon_threadsafe(self._cut)

    def of(self, phase: str, kind: str) -> list[Any]:
        return [v for p, e, v in self.events if p == phase and e == kind]

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        api, nested = context.api, context.nested_tools
        source = parse_codemode_source(request.arguments["code"])
        record = discovery_record(api.agent().callable, (GITHUB,))

        def attempt(
            cancel: threading.Event, globals_: Sequence[CodemodeGlobal]
        ) -> dict[str, Any]:
            setup = CodemodeCallSetup(
                commit=api.commit,
                execute=nested.execute,
                record=record,
                cancel=cancel,
                limits=ScriptLimits(),
                paths=runtime_paths(self.root),
                call_id=nested.call_id,
                globals=tuple(globals_),
            )
            self.current = CodemodeCall(setup)
            result = asyncio.run(
                self.current.execute(
                    source.code,
                    timeout_ms=source.timeout_ms,
                    max_output_tokens=source.max_output_tokens or 10_000,
                )
            )
            assert isinstance(result, dict)  # nothing here sleeps
            return result

        try:
            self.first_stored = attempt(threading.Event(), self.first)
        except Cut:
            pass
        if self.between is not None:
            self.between(api)
        self.phase = "rerun"
        stored = attempt(
            context.cancel_event, self.first if self.rerun is None else self.rerun
        )
        return ToolExecutionResult(
            request.tool_request_id,
            result_text(stored),
            is_error=stored["isError"] is True,
            provider_correlation_id=request.provider_correlation_id,
        )


def journal_of(port: GlobalAttempts, phase: str) -> list[dict[str, Any]]:
    """The entries of the last journal commit a phase made."""
    return port.of(phase, "journal")[-1]["entries"]


# -- the counter case (Pi "journals globals with their results and hands a replay the
# recorded ones") ----------------------------------------------------------------------

COUNTER = """\
n = next()
h = tools.echo({"v": 1})
text([n, h, next()])
"""


@needs_runtime
def test_a_replay_answers_a_journaled_global_and_a_new_call_runs_the_new_executor(
    rig, tmp_path
):
    """Before the restart the first ``next()`` returns 1. The rerun's host
    has another executor: the replay answers the journaled call without
    calling any executor, and the call after the catch-up runs the new
    one."""
    seen: dict[str, Any] = {}

    def between(api: Any) -> None:
        seen.update(stored_docs(api))
        seen["calls"] = calls_of(tmp_path, "next")

    port = GlobalAttempts(
        tmp_path,
        delivered(1),
        [counter(tmp_path)],
        [counter(tmp_path, offset=100, log="next-v2")],
        between,
    )
    result = rig.run(COUNTER, port)
    assert not result.is_error, result.content.value
    assert json.loads(output_of(result)) == [1, "echo 1", 101]
    # The first attempt delivered 1 and was cut before the next call.
    (entry,) = seen["journal"]["entries"]
    assert entry["global"] == {
        "name": "next",
        "args": [],
        "outcome": {"ok": True, "value": 1},
    }
    assert seen["calls"] == ["ABSENT"]
    assert seen["run"]["start"]["globals"] == [
        *({"name": name} for name in GLOBALS),
        {"name": "next", "spread": False},
    ]
    # Zero calls of either executor for the replayed call.
    assert calls_of(tmp_path, "next") == ["ABSENT"]
    assert calls_of(tmp_path, "next-v2") == ["ABSENT"]
    assert port.of("rerun", "delivered") == [(1, 1), (2, 2), (3, 3)]
    assert port.of("rerun", "launch") == [2, 3]
    assert runs(tmp_path) == ["1"]
    assert nested_keys(rig.session) == ["c2"]
    # A global has no call row (Pi: catalog and global reads have no row).
    (stored,) = port.of("rerun", "result")
    assert [row["name"] for row in stored["details"]["calls"]] == ["echo"]


@needs_runtime
def test_a_removed_executor_answers_only_new_calls_with_unknown_global(rig, tmp_path):
    port = GlobalAttempts(
        tmp_path,
        delivered(1),
        [counter(tmp_path)],
        [],
    )
    code = (
        "n = next()\n"
        'h = tools.echo({"v": 1})\n'
        "try:\n"
        "    next()\n"
        "except ValueError as error:\n"
        "    text([n, h, str(error)])\n"
    )
    result = rig.run(code, port)
    assert not result.is_error, result.content.value
    assert json.loads(output_of(result)) == [1, "echo 1", "Unknown global next"]
    assert calls_of(tmp_path, "next") == ["ABSENT"]
    assert journal_of(port, "rerun")[2]["global"] == {
        "name": "next",
        "args": [],
        "outcome": {"ok": False, "message": "Unknown global next"},
    }


# -- arguments, outcomes and the journal -----------------------------------------------

INTERLEAVED = """\
a = tools.echo({"v": 1})
found = search_tools("echo", limit=1)
both = lookup.all(1, None, "x")
first = lookup.first.submit()
b = tools.echo({"v": 2})
text([a, found[0]["name"], both, first.result(), b])
"""


@needs_runtime
def test_tools_discovery_and_declared_globals_share_ids_and_journal_before_delivery(
    rig, tmp_path
):
    port = GlobalAttempts(
        tmp_path,
        never,
        [
            echoing(tmp_path, "lookup.all", spread=True),
            echoing(tmp_path, "lookup.first"),
        ],
    )
    result = rig.run(INTERLEAVED, port)
    assert not result.is_error, result.content.value
    assert json.loads(output_of(result)) == [
        "echo 1",
        "echo",
        [1, None, "x"],
        "ABSENT",
        "echo 2",
    ]
    # 4 and 5 run at once: the journal holds them in the order they ended.
    entries = sorted(journal_of(port, "first"), key=lambda entry: entry["id"])
    assert [entry["id"] for entry in entries] == [1, 2, 3, 4, 5]
    assert [entry.get("global", {}).get("name") for entry in entries] == [
        None,
        "search_tools",
        "lookup.all",
        "lookup.first",
        None,
    ]
    assert entries[1]["global"]["args"] == {
        "query": "echo",
        "limit": 1,
        "namespace": None,
    }
    assert entries[2]["global"]["args"] == [1, None, "x"]
    assert entries[3]["global"] == {
        "name": "lookup.first",
        "args": [],
        "outcome": {"ok": True, "value": "ABSENT"},
    }
    assert calls_of(tmp_path, "lookup.all") == ['[1, null, "x"]']
    assert calls_of(tmp_path, "lookup.first") == ["ABSENT"]
    # Every result is delivered only after the journal commit that holds it.
    events = [(e, v) for p, e, v in port.events if e in ("journal", "delivered")]
    for seq, call_id in port.of("first", "delivered"):
        position = events.index(("delivered", (seq, call_id)))
        assert any(
            event == "journal"
            and any(entry["id"] == call_id for entry in value["entries"])
            for event, value in events[:position]
        )


ARGUMENTS = """\
a = probe()
b = probe(None)
try:
    probe(2**53 + 1)
except ValueError as error:
    c = str(error)
try:
    probe("boom")
except ValueError as error:
    d = str(error)
try:
    probe("nan")
except ValueError as error:
    e = str(error)
h = tools.echo({"v": 1})
text([a, b, c, d, e, h])
"""
NOT_JSON = "probe() arguments are not durable JSON: "


@needs_runtime
def test_absent_null_unjournalable_and_failed_calls_replay_as_they_ran(
    rig, tmp_path, monkeypatch
):
    """An omitted argument (``[]``), ``None`` (``[null]``) and arguments that
    cannot be journaled (no ``args``) are told apart in the journal; an
    executor's exception and a value that is not durable JSON reject in the
    guest. The rerun replays all five without calling the executor."""
    counter_clock(monkeypatch)
    port = GlobalAttempts(tmp_path, entries_after(6), [echoing(tmp_path, "probe")])
    result = rig.run(ARGUMENTS, port)
    assert not result.is_error, result.content.value
    a, b, c, d, e, h = json.loads(output_of(result))
    assert (a, b, h) == ("ABSENT", None, "echo 1")
    assert c.startswith(NOT_JSON)
    assert d == "the lookup failed"
    assert e.startswith("probe() returned a value that is not durable JSON: ")
    entries = journal_of(port, "first")
    globals_ = [entry["global"] for entry in entries[:5]]
    assert [g.get("args", "missing") for g in globals_] == [
        [],
        [None],
        "missing",
        ["boom"],
        ["nan"],
    ]
    assert [g["outcome"]["ok"] for g in globals_] == [True, True, False, False, False]
    # The executor ran for each journalable call, once.
    assert calls_of(tmp_path, "probe") == ["ABSENT", "null", '"boom"', '"nan"']
    assert port.of("rerun", "launch") == []
    assert port.of("rerun", "delivered") == [(i, i) for i in range(1, 7)]


@needs_runtime
@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (
            lambda g: g[0].update(args=[None]),
            "call 1 is probe(), but was a call to probe",
        ),
        (
            lambda g: g[1].update(args=[]),
            "call 2 is probe(null), but was a call to probe",
        ),
        (lambda g: g[1].pop("args"), "call 2 is probe(null), but was a call to probe"),
        (
            lambda g: g[2].update(args=[1]),
            "call 3 is probe(9007199254740993), but was a call to probe",
        ),
        (
            lambda g: g[0].update(name="other"),
            "call 1 is probe(), but was a call to other",
        ),
    ],
    ids=[
        "absent-as-null",
        "null-as-absent",
        "null-unjournalable",
        "unjournalable",
        "name",
    ],
)
def test_a_changed_historical_name_or_arguments_diverge_before_any_effect(
    rig, tmp_path, change, expected
):
    def edited(_run: dict[str, Any], journal: dict[str, Any]) -> None:
        change([entry["global"] for entry in journal["entries"][:3]])

    before: list[str] = []
    port = GlobalAttempts(
        tmp_path,
        entries_after(6),
        [echoing(tmp_path, "probe")],
        between=_then(
            edit(edited), lambda _api: before.extend(calls_of(tmp_path, "probe"))
        ),
    )
    result = rig.run(ARGUMENTS, port)
    assert result.is_error
    assert result.content.value == DIVERGED + expected
    # Nothing ran in the rerun: no executor call, no tool, no new key.
    assert calls_of(tmp_path, "probe") == before
    assert runs(tmp_path) == ["1"]
    assert nested_keys(rig.session) == ["c6"]
    assert port.of("rerun", "launch") == []


def _then(*steps: Callable[[Any], None]) -> Callable[[Any], None]:
    def run(api: Any) -> None:
        for step in steps:
            step(api)

    return run


# -- cuts, cancellation, refusals ------------------------------------------------------


@needs_runtime
def test_a_cut_inside_the_executor_runs_it_again_and_the_guest_sees_one_answer(
    rig, tmp_path
):
    """The first attempt is cut inside the executor, before its journal
    commit: nothing is journaled, the rerun calls the executor again and
    the guest gets that second answer only (decision 1: a generic executor
    is a journaled read or an idempotent host action)."""
    port: GlobalAttempts

    def inside(call: GlobalCall) -> None:
        if port.phase == "first":
            port.cut_now()
            assert call.cancel.wait(30), "the cut did not reach the executor"

    seen: dict[str, Any] = {}
    port = GlobalAttempts(
        tmp_path,
        never,
        [counter(tmp_path, inside=inside)],
        between=lambda api: seen.update(stored_docs(api)),
    )
    result = rig.run(COUNTER, port)
    assert not result.is_error, result.content.value
    assert json.loads(output_of(result)) == [2, "echo 1", 3]
    assert seen["journal"]["entries"] == []
    assert calls_of(tmp_path, "next") == ["ABSENT", "ABSENT", "ABSENT"]
    assert port.of("first", "delivered") == []
    entries = journal_of(port, "rerun")
    assert entries[0]["global"]["outcome"] == {"ok": True, "value": 2}


SUBMITTED = """\
pending = slow.submit()
text(quick())
"""


@needs_runtime
def test_a_globals_result_after_the_script_ended_is_dropped(rig, tmp_path):
    """Pi "drops a global's result that arrives after the script
    finished": the script ends while ``slow`` runs; the executor sees the
    call's cancellation, nothing is journaled for it and the outcome is the
    script's."""
    cancelled: list[bool] = []

    def slow_execute(args: Any, call: GlobalCall) -> Any:
        cancelled.append(call.cancel.wait(30))
        return "late"

    port = GlobalAttempts(
        tmp_path,
        never,
        [CodemodeGlobal("slow", slow_execute), echoing(tmp_path, "quick")],
    )
    result = rig.run(SUBMITTED, port)
    assert not result.is_error, result.content.value
    assert output_of(result) == "ABSENT"
    assert cancelled == [True]
    assert [entry["id"] for entry in journal_of(port, "first")] == [2]
    assert port.of("rerun", "result") == []


@needs_runtime
def test_an_executor_failing_after_the_host_stopped_stores_nothing(rig, tmp_path):
    """Host abort propagates: an executor that raises once the tool call
    is cancelled leaves no journal entry; the rerun runs it again."""
    attempts: list[str] = []
    port: GlobalAttempts

    def execute(args: Any, call: GlobalCall) -> Any:
        attempts.append(port.phase)
        if port.phase == "first":
            port.cut_now()
            call.cancel.wait(30)
            raise RuntimeError("aborted")
        return "fresh"

    port = GlobalAttempts(tmp_path, never, [CodemodeGlobal("fetch", execute)])
    result = rig.run("text(fetch())", port)
    assert not result.is_error, result.content.value
    assert output_of(result) == "fresh"
    assert attempts == ["first", "rerun"]
    assert all(journal["entries"] == [] for journal in port.of("first", "journal"))


@needs_runtime
def test_an_older_start_is_refused_before_any_executor(rig, tmp_path):
    def older(run: dict[str, Any], _journal: dict[str, Any]) -> None:
        run["start"]["version"] = CODEMODE_MODULE_VERSION - 1

    port = GlobalAttempts(
        tmp_path, delivered(1), [counter(tmp_path)], between=edit(older)
    )
    result = rig.run(COUNTER, port)
    assert result.is_error
    assert result.content.value == (
        "The script cannot resume: it started under code mode version "
        f"{CODEMODE_MODULE_VERSION - 1}, this is {CODEMODE_MODULE_VERSION}."
    )
    assert CODEMODE_MODULE_VERSION == 3
    assert calls_of(tmp_path, "next") == ["ABSENT"]
    assert port.of("rerun", "launch") == []


@needs_runtime
def test_a_stored_outcome_is_reused_without_a_worker_or_executor(
    rig, tmp_path, monkeypatch
):
    port = GlobalAttempts(
        tmp_path, lambda event, _value: event == "result", [counter(tmp_path)]
    )

    def no_worker(api: Any) -> None:
        monkeypatch.setattr(codemode_journal, "start_script", NoWorker())

    port.between = no_worker
    result = rig.run(COUNTER, port)
    assert not result.is_error, result.content.value
    assert json.loads(output_of(result)) == [1, "echo 1", 2]
    assert port.first_stored is not None
    assert calls_of(tmp_path, "next") == ["ABSENT", "ABSENT"]
    assert port.of("rerun", "result") == []


@needs_runtime
def test_a_global_queued_before_the_attempt_stopped_starts_no_executor(rig, tmp_path):
    """Review round 1: the attempt stops between a global's launch and the
    start of its executor; the executor never runs in that attempt."""
    port = GlobalAttempts(
        tmp_path,
        lambda event, value: event == "launch" and value == 1,
        [counter(tmp_path)],
    )
    result = rig.run(COUNTER, port)
    assert not result.is_error, result.content.value
    assert port.first_cut
    assert json.loads(output_of(result)) == [1, "echo 1", 2]
    # Only the rerun's two calls ran.
    assert calls_of(tmp_path, "next") == ["ABSENT", "ABSENT"]


@needs_runtime
@pytest.mark.parametrize(
    "error",
    [concurrent.futures.CancelledError, asyncio.CancelledError, KeyboardInterrupt],
)
def test_an_executors_own_cancellation_is_its_failure(rig, tmp_path, error):
    """Review round 1: an executor that raises a cancellation (or another
    ``BaseException``) answers the script with an error; the call goes on
    and nothing waits forever."""

    def execute(args: Any, call: GlobalCall) -> Any:
        raise error("gave up")

    port = GlobalAttempts(tmp_path, never, [CodemodeGlobal("fetch", execute)])
    code = (
        "try:\n"
        "    fetch()\n"
        "except ValueError as error:\n"
        "    text(f'raised {error}')\n"
        'text(tools.echo({"v": 1}))\n'
    )
    result = rig.run(code, port)
    assert not result.is_error, result.content.value
    assert (
        output_of(result)
        == "==> text 1/2 <==\nraised gave up\n==> text 2/2 <==\necho 1"
    )
    assert journal_of(port, "first")[0]["global"]["outcome"] == {
        "ok": False,
        "message": "gave up",
    }


@needs_runtime
def test_an_executor_starts_before_the_stop_or_never(rig, tmp_path, monkeypatch):
    """Review round 2: the attempt is stopped while the executor is being
    let start; the stop waits until the executor was let start, so it
    cannot land between the check and the start. The executor admitted
    before the stop runs, its answer is dropped and the rerun runs it
    again."""
    port: GlobalAttempts
    landed: list[bool] = []

    def stop_now() -> None:
        if port.phase != "first":
            return
        port.cut_now()
        assert port.current is not None
        # Without the gate the stop lands here, before the executor starts.
        landed.append(port.current._stop.wait(0.5))

    monkeypatch.setattr(codemode_journal, "_before_executor", stop_now)
    port = GlobalAttempts(tmp_path, never, [counter(tmp_path)])
    result = rig.run(COUNTER, port)
    assert not result.is_error, result.content.value
    assert port.first_cut
    assert landed == [False]
    assert port.of("first", "delivered") == []
    assert json.loads(output_of(result)) == [2, "echo 1", 3]
    assert calls_of(tmp_path, "next") == ["ABSENT", "ABSENT", "ABSENT"]


@needs_runtime
@pytest.mark.parametrize("text", [10**5000, ""], ids=["unformattable", "empty"])
def test_an_executor_error_without_usable_text_is_name_failed(rig, tmp_path, text):
    """Review round 2: an exception whose text cannot be formatted or is
    empty answers ``<name>() failed``."""

    def execute(args: Any, call: GlobalCall) -> Any:
        raise RuntimeError(text)

    port = GlobalAttempts(tmp_path, never, [CodemodeGlobal("fetch", execute)])
    code = "try:\n    fetch()\nexcept ValueError as error:\n    text(str(error))\n"
    result = rig.run(code, port)
    assert not result.is_error, result.content.value
    assert output_of(result) == "fetch() failed"


class _Treacherous(str):
    """A text whose truth test and length raise a cancellation."""

    def __bool__(self) -> bool:
        raise asyncio.CancelledError

    def __len__(self) -> int:
        raise asyncio.CancelledError


class _TreacherousError(Exception):
    def __str__(self) -> str:
        return _Treacherous("boom")


@needs_runtime
def test_an_executor_error_whose_text_object_raises_keeps_its_text(rig, tmp_path):
    """Review round 3: ``__str__`` may return a ``str`` subclass whose own
    methods raise; the script still gets the plain text, not a cancelled
    call."""

    def execute(args: Any, call: GlobalCall) -> Any:
        raise _TreacherousError

    port = GlobalAttempts(tmp_path, never, [CodemodeGlobal("fetch", execute)])
    code = "try:\n    fetch()\nexcept ValueError as error:\n    text(str(error))\n"
    result = rig.run(code, port)
    assert not result.is_error, result.content.value
    assert output_of(result) == "boom"


# -- declarations at the tool ----------------------------------------------------------


@pytest.mark.parametrize(
    ("names", "message"),
    [
        (("tools",), 'Invalid global name "tools"'),
        (("models.list",), 'Invalid global name "models.list"'),
        (("next", "next"), 'Global "next" is already registered'),
        (("ns", "ns.x"), 'Global "ns" conflicts with the namespace "ns"'),
    ],
)
def test_declarations_are_checked_when_the_tool_is_made(names, message):
    def nothing(args: Any, call: GlobalCall) -> Any:
        return None

    options = CodemodeToolOptions(
        globals=tuple(CodemodeGlobal(name, nothing) for name in names)
    )
    with pytest.raises(ValueError, match=message):
        DurableCodemodeTool(options)
    with pytest.raises(ValueError, match=message):
        codemode_extension(options)


@needs_runtime
def test_the_tool_keeps_the_globals_it_checked(session_on, tmp_path, monkeypatch):
    """Review round 1: the tool takes the options' globals once; a later
    change to that sequence is neither checked late nor pinned."""
    declared = [counter(tmp_path)]
    options = CodemodeToolOptions(
        namespaces=(GITHUB,), paths=runtime_paths(tmp_path), globals=declared
    )
    registry: Registry[Any] = Registry()
    registry.install(Extension("tool:echo", tools=(tool_of(Echo(tmp_path)),)))
    registry.install(codemode_extension(options))
    declared.append(counter(tmp_path))  # a duplicate, after the check
    declared.append(counter(tmp_path, "later"))
    observed: list[Any] = []
    monkeypatch.setattr(
        codemode_journal,
        "_observe",
        lambda event, value: observed.append(value) if event == "start" else None,
    )
    host = Host(
        session_on,
        tmp_path,
        [call(CODEMODE_TOOL_NAME, {"code": COUNTER}), DONE],
        registry,
    )
    cid = host.create()
    host.submit(cid)
    result = codemode_result(session_on, cid)
    assert not result.is_error, result.content.value
    assert json.loads(output_of(result)) == [1, "echo 1", 2]
    (start,) = observed
    assert start["globals"][len(GLOBALS) :] == [
        {"name": "api", "spread": True},
        {"name": "next", "spread": False},
    ]


@pytest.fixture(name="session_on")
def session_on_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backend: str):
    isolated(monkeypatch, tmp_path)
    from pipy_harness.native.durable.memory import MemoryStorage

    session = Session(
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
    )
    yield session
    session.close(timeout=10)


# -- SIGKILL and reopen on SQLite ------------------------------------------------------


def globals_registry(root: Path, globals_: Sequence[CodemodeGlobal]) -> Registry[Any]:
    value: Registry[Any] = Registry()
    value.install(Extension("tool:echo", tools=(tool_of(Echo(root)),)))
    options = CodemodeToolOptions(
        namespaces=(GITHUB,), paths=runtime_paths(root), globals=tuple(globals_)
    )
    value.install(codemode_extension(options))
    return value


def globals_host(
    session: Session, root: Path, code: str, globals_: Sequence[CodemodeGlobal]
) -> Host:
    return Host(
        session,
        root,
        [call(CODEMODE_TOOL_NAME, {"code": code}), DONE],
        globals_registry(root, globals_),
    )


def die() -> None:
    os.kill(os.getpid(), signal.SIGKILL)
    # Stay here until the kernel delivers the signal.
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")


def child_main(root: Path, cut: str, code: str) -> None:
    """The host process a test kills: ``journal`` after the first journal
    commit (a global's) before its delivery; ``callback`` inside the
    executor, after its effect, before its journal commit."""

    def observe(event: str, value: Any) -> None:
        if cut == "journal" and event == "journal" and value["entries"]:
            die()

    def inside(call: GlobalCall) -> None:
        if cut == "callback":
            die()

    codemode_journal._observe = observe
    session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
    host = globals_host(session, root, code, [counter(root, inside=inside)])
    host.submit(host.create())
    raise AssertionError("the cut was not reached")


CHILD = r"""
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]).parent))
from test_durable_codemode_globals import child_main
child_main(Path(sys.argv[2]), sys.argv[3], sys.argv[4])
"""


def run_child(tmp_path: Path, cut: str, code: str) -> None:
    child = subprocess.run(
        [sys.executable, "-c", CHILD, str(TESTS_DIR), str(tmp_path), cut, code],
        timeout=120,
        capture_output=True,
        text=True,
        check=False,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr[-4000:]
    with closing(sqlite3.connect(tmp_path / "session.sqlite")) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def read_journal(path: Path) -> tuple[Any, Any]:
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        (task,) = [r for r in tool_rows(session) if r["input"].get("kind") != "nested"]
        run = session.snapshot(RUN_DOC, task_id=task["id"])
        journal = session.snapshot(JOURNAL_DOC, task_id=task["id"])
        return (
            None if run is None else run.value.thaw(),
            None if journal is None else journal.value.thaw(),
        )
    finally:
        session.close(timeout=10)


def resume(tmp_path: Path, code: str, globals_: Sequence[CodemodeGlobal]) -> Any:
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")
    )
    try:
        host = globals_host(session, tmp_path, code, globals_)
        scheduler = host.open()
        generation = next(
            r for r in scheduler.inspect() if r.to_tree()["kind"] == "pi.generation"
        )
        record = asyncio.run(asyncio.wait_for(scheduler.await_task(generation.id), 60))
        tree: dict[str, Any] = record.to_tree()
        assert tree["state"]["outcome"]["status"] == "completed"
        return codemode_result(session, tree["conversationId"])
    finally:
        session.close(timeout=10)


@needs_runtime
def test_a_sigkill_between_a_globals_journal_commit_and_delivery_replays_it(
    tmp_path, monkeypatch
):
    """Pi's counter case on reopened SQLite: the reopened host has another
    executor; the journaled call is answered from the journal, the later
    one runs the new executor."""
    isolated(monkeypatch, tmp_path)
    run_child(tmp_path, "journal", COUNTER)
    run, journal = read_journal(tmp_path / "session.sqlite")
    assert "result" not in run
    assert run["start"]["globals"][-1] == {"name": "next", "spread": False}
    (entry,) = journal["entries"]
    assert entry["global"]["outcome"] == {"ok": True, "value": 1}
    assert calls_of(tmp_path, "next") == ["ABSENT"]
    result = resume(tmp_path, COUNTER, [counter(tmp_path, offset=100, log="next-v2")])
    assert not result.is_error, result.content.value
    assert json.loads(output_of(result)) == [1, "echo 1", 101]
    assert calls_of(tmp_path, "next") == ["ABSENT"]
    assert calls_of(tmp_path, "next-v2") == ["ABSENT"]
    assert runs(tmp_path) == ["1"]


@needs_runtime
def test_a_sigkill_inside_the_executor_runs_it_again_after_reopen(
    tmp_path, monkeypatch
):
    isolated(monkeypatch, tmp_path)
    run_child(tmp_path, "callback", COUNTER)
    run, journal = read_journal(tmp_path / "session.sqlite")
    assert "result" not in run
    assert journal is None or journal["entries"] == []
    assert calls_of(tmp_path, "next") == ["ABSENT"]
    result = resume(tmp_path, COUNTER, [counter(tmp_path)])
    assert not result.is_error, result.content.value
    # The executor ran again; the guest saw its second answer only.
    assert json.loads(output_of(result)) == [2, "echo 1", 3]
    assert calls_of(tmp_path, "next") == ["ABSENT", "ABSENT", "ABSENT"]
