"""DE36d: restart stress of the durable codemode tool with the real guest.

``docs/specs/2026-12-08-durable-de36-slices.md`` decision 13: scripts that
mix sequential and submitted tool calls, discovery globals, clock and
randomness reads run through repeated SIGKILLs of the host process at
seeded points (after a journal or count commit, a delivery, an admission or
the outcome's commit), rerun after a reopen until the call settles. Every
run must end with the uninterrupted run's output; every key is admitted
once; every fixture tool runs once per key, or once more for each kill that
found it running (``echo`` is replay-safe, so a reopen runs it again); and a
rerun admits nothing before its barrier passed: no launch before the idle
that acknowledged its last replayed result, and no tool run for a call the
journal already answered. SQLite through a child process per attempt (the
hook blocks after the kill, as DE35b's); Memory has no reopen, so its rerun
is forced in process through the cancel event (DE35 decision 28) with
``test_durable_codemode_replay.py``'s harness.

A kill point is an event kind and its occurrence (the second ``admission``,
the third ``journal`` commit). Each script has a fixed schedule of its
points (``POINTS``: how many of each kind its uninterrupted run passes,
listed kind by kind), so a seed always names the same point. The first kill
of seed ``n`` is the ``(n mod E)``-th of the ``E`` points (from 0), so 30
seeds cover every point of each script; later attempts are killed again or
not as the seed's generator says (one in three), the fourth never, and none
once the outcome is stored (a reopen then returns it and passes no point).
A point an attempt does not reach (a run may batch its journal commits
otherwise) is cut at the outcome's commit, so every scheduled kill happens.
The seed is printed and is part of the test id, so a failure reproduces
with ``-k``.

The call's clock is pinned for the stress: the start reads ``STARTED_AT``
and a result's ``at`` is ``STARTED_AT + 1000 * id`` (the attempt's
``_Finished`` seam), so a live result after a restart has the time the
uninterrupted run gave it and the output can be compared whole.
"""

from __future__ import annotations

import json
import os
import random
import signal
import sqlite3
import subprocess
import sys
import threading
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from test_durable_codemode_replay import Attempts, Rig, output_of
from test_durable_codemode_tool import (
    codemode_host,
    codemode_result,
    needs_runtime,
    resume,
    runs,
    tool_rows,
)
from test_tool_boundaries import isolated

from pipy_harness.native.durable import codemode_journal
from pipy_harness.native.durable.codemode_docs import JOURNAL_DOC, RUN_DOC
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

TESTS_DIR = Path(__file__).parent
STARTED_AT = 1_768_471_200_000
SEED = 1
KILL_EVENTS = ("journal", "delivered", "admission", "result")
SEEDS = 30
MEMORY_SEEDS = 6
MAX_ATTEMPTS = 4
# How many fewer journal commits a run of a script whose results and counts
# can share a commit may make than its schedule lists.
JOURNAL_SLACK = 2
# The chance that an attempt after the first is killed again.
KILL_AGAIN = 1 / 3

# The kill points each script's uninterrupted run passes, by kind. The
# admissions, deliveries and the outcome are fixed by the script; the
# journal commits are what the reference runs show (results and counts
# that arrive together share a commit, so a run may have fewer).
POINTS = {
    "mixed": {"admission": 4, "delivered": 6, "journal": 12, "result": 1},
    "sequential": {"admission": 3, "delivered": 3, "journal": 6, "result": 1},
    "submitted": {"admission": 3, "delivered": 4, "journal": 8, "result": 1},
}

SCRIPTS = {
    # Sequential calls with clock and randomness read between them.
    "sequential": (
        "import random, time\n"
        'a = tools.echo({"v": "s1"})\n'
        "t1, r1 = time.time(), random.random()\n"
        'b = tools.echo({"v": "s2"})\n'
        'c = tools.echo({"v": "s3"})\n'
        "text([a, b, c, t1, r1, time.time(), random.random()])\n"
    ),
    # Submitted calls, a discovery global answered while they run, then a
    # sequential call; the clock is read after it (its ``at`` is the
    # largest, whatever order the earlier results arrived in).
    "submitted": (
        "import random, time\n"
        'p = tools.echo.submit({"v": "p1"})\n'
        'q = tools.echo.submit({"v": "p2"})\n'
        'found = search_tools("echo", limit=1)\n'
        "first = [p.result(), q.result()]\n"
        'd = tools.echo({"v": "p3"})\n'
        "text([first, found[0]['name'], d, time.time(), random.random()])\n"
    ),
    # Globals around a namespaced tool, submitted calls, randomness and a
    # uuid drawn between results.
    "mixed": (
        "import random, uuid\n"
        'shown = describe_namespace("github")\n'
        'a = tools.mcp__github__echo({"v": "g1"})\n'
        'pending = [tools.echo.submit({"v": f"m{n}"}) for n in range(2)]\n'
        "values = [x.result() for x in pending]\n"
        "r = random.random()\n"
        'missing = describe_namespace("nope")\n'
        'b = tools.echo({"v": "g2"})\n'
        "text([len(shown) > 0, a, values, r, str(uuid.uuid4()), missing, b])\n"
    ),
}


# -- the pinned clock -----------------------------------------------------------------------


def _finished(call_id: int, _at: int, *rest: Any, **kwargs: Any) -> Any:
    return _REAL_FINISHED(call_id, STARTED_AT + 1000 * call_id, *rest, **kwargs)


_REAL_FINISHED = codemode_journal._Finished


def pin_stress_clock(set_attr: Any) -> None:
    """``set_attr(module, name, value)``: monkeypatch's in a test, plain
    ``setattr`` in a child."""
    set_attr(codemode_journal, "_now", lambda: STARTED_AT)
    set_attr(codemode_journal, "_Finished", _finished)
    set_attr(codemode_journal, "secrets", SimpleNamespace(randbits=lambda _bits: SEED))


def plain(event: str, value: Any) -> Any:
    """An ``_observe`` value as JSON for the trace."""
    if event == "call":
        return [value.id, value.target, value.name, value.args]
    if event == "journal":
        return {
            "entries": [entry["id"] for entry in value["entries"]],
            "firstIssued": value.get("firstIssued"),
        }
    if event in ("idle", "delivered"):
        return list(value)
    if event in ("launch", "admission"):
        return value
    return None


# -- the child: one attempt ------------------------------------------------------------------


def die() -> None:
    os.kill(os.getpid(), signal.SIGKILL)
    # Stay here until the kernel delivers the signal.
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")


Point = tuple[str, int]


def schedule(script: str) -> list[Point]:
    """The script's kill points, kind by kind: the same for every run."""
    return [
        (kind, n) for kind, count in POINTS[script].items() for n in range(1, count + 1)
    ]


def child_main(root: Path, attempt: int, kill: Point | None, code: str) -> None:
    """One attempt in a host process of its own: the first creates the
    session and submits the call, a later one reopens it and lets its
    generation finish. ``kill`` SIGKILLs the process at that point, or at
    the outcome's commit when the attempt does not reach it; each event is
    in ``trace-<attempt>.jsonl`` before it can be the kill point, and the
    kill is recorded there as ``["killed", [kind, n]]``."""

    trace = open(root / f"trace-{attempt}.jsonl", "a", encoding="utf-8")  # noqa: SIM115
    seen: Counter[str] = Counter()

    def write(line: Any) -> None:
        trace.write(json.dumps(line) + "\n")
        trace.flush()

    def observe(event: str, value: Any) -> None:
        write([event, plain(event, value)])
        if event not in KILL_EVENTS:
            return
        seen[event] += 1
        if kill is not None and ((event, seen[event]) == kill or event == "result"):
            write(["killed", [event, seen[event]]])
            die()

    pin_stress_clock(setattr)
    codemode_journal._observe = observe
    path = root / "session.sqlite"
    if not path.exists():
        session = Session(open_sqlite_storage(str(path), mode="create"))
        try:
            host = codemode_host(session, root, code)
            cid = host.create()
            host.submit(cid)
            result = codemode_result(session, cid)
        finally:
            session.close(timeout=10)
    else:
        result, _keys = resume(root, code)
    (root / f"result-{attempt}.json").write_text(
        json.dumps({"text": result.content.value, "isError": result.is_error})
    )


CHILD = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]).parent))
from test_codemode_replay_stress import child_main
kill = None if sys.argv[4] == "-" else (sys.argv[4], int(sys.argv[5]))
child_main(Path(sys.argv[2]), int(sys.argv[3]), kill, sys.argv[6])
"""


def run_attempt(root: Path, attempt: int, kill: Point | None, code: str) -> bool:
    """True when the attempt was killed, False when it finished."""
    kind, n = kill if kill is not None else ("-", 0)
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD,
            str(TESTS_DIR),
            str(root),
            str(attempt),
            kind,
            str(n),
            code,
        ],
        timeout=120,
        env={**os.environ},
        capture_output=True,
        text=True,
        check=False,
    )
    if child.returncode == -signal.SIGKILL:
        with closing(sqlite3.connect(root / "session.sqlite")) as db:
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        return True
    assert child.returncode == 0, child.stderr[-4000:]
    return False


# -- what storage and the traces hold ----------------------------------------------------------


@dataclass
class Nested:
    key: str
    value: Any
    terminal: bool


@dataclass
class State:
    run: dict[str, Any] | None
    journal: dict[str, Any] | None
    nested: list[Nested]

    @property
    def found(self) -> int:
        """Journal entries a rerun replays."""
        return 0 if self.journal is None else len(self.journal["entries"])

    @property
    def rerun(self) -> bool:
        """The next attempt is a rerun that runs a worker."""
        return self.run is not None and "start" in self.run and "result" not in self.run

    def answered(self) -> set[Any]:
        """Values of tool calls the journal answered."""
        if self.journal is None:
            return set()
        ids = {f"c{entry['id']}" for entry in self.journal["entries"]}
        return {n.value for n in self.nested if n.key in ids}


def nested_of(session: Session) -> list[Nested]:
    return [
        Nested(
            row["input"]["key"],
            row["input"]["call"]["arguments"].get("v"),
            row["state"]["status"] == "terminal",
        )
        for row in tool_rows(session)
        if row["input"].get("kind") == "nested"
    ]


def read_state(path: Path) -> State:
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        (task,) = [
            row for row in tool_rows(session) if row["input"].get("kind") != "nested"
        ]
        run = session.snapshot(RUN_DOC, task_id=task["id"])
        journal = session.snapshot(JOURNAL_DOC, task_id=task["id"])
        return State(
            None if run is None else cast(dict[str, Any], run.value.thaw()),
            None if journal is None else cast(dict[str, Any], journal.value.thaw()),
            nested_of(session),
        )
    finally:
        session.close(timeout=10)


def trace_of(root: Path, attempt: int) -> list[tuple[str, Any]]:
    path = root / f"trace-{attempt}.jsonl"
    if not path.exists():
        return []
    return [tuple(json.loads(line)) for line in path.read_text().splitlines()]


def assert_barrier_first(events: list[tuple[str, Any]], found: int, label: str) -> None:
    """A rerun launches nothing before the idle that acknowledged its last
    replayed result (``seq`` ``found``; the first run's for a rerun without
    entries): that idle is where its barrier passes and it releases."""
    passed = False
    for event, value in events:
        if event == "idle" and value[0] >= found:
            passed = True
        if event in ("launch", "admission"):
            assert passed, f"{label}: {event} {value} before the barrier passed"


def assert_once_per_key(nested: list[Nested], label: str) -> None:
    keys = Counter(n.key for n in nested)
    assert all(count == 1 for count in keys.values()), f"{label}: keys {keys}"


def assert_runs(ran: list[str], expected: list[str], extra: Counter[str], label: str):
    """Each tool ran once per key, or once more per kill that found it
    running."""
    counts = Counter(ran)
    assert set(counts) == set(expected), f"{label}: runs {ran}, expected {expected}"
    for value, count in counts.items():
        assert count <= 1 + extra[value], f"{label}: {value} ran {count} times"


# -- the uninterrupted run ----------------------------------------------------------------------


@dataclass(frozen=True)
class Reference:
    text: str
    output: str
    runs: tuple[str, ...]
    keys: tuple[str, ...]
    # How many kill points of each kind the uninterrupted run passed.
    points: dict[str, int]


_references: dict[str, Reference] = {}
_references_lock = threading.Lock()


def output_text(text: str) -> str:
    assert "Output:\n" in text, text
    return text.split("Output:\n", 1)[1]


def reference(name: str, base: Path) -> Reference:
    """The uninterrupted run on SQLite in a host process of its own, once
    per script and test process."""
    with _references_lock:
        if name not in _references:
            root = base / f"reference-{name}"
            root.mkdir()
            assert not run_attempt(root, 0, None, SCRIPTS[name])
            result = json.loads((root / "result-0.json").read_text())
            assert result["isError"] is False, result["text"]
            state = read_state(root / "session.sqlite")
            assert_once_per_key(state.nested, f"reference {name}")
            ran = runs(root)
            # Each call's value is unique, so a run names its key.
            assert len(ran) == len(set(ran)) == len(state.nested), ran
            points = Counter(e for e, _v in trace_of(root, 0) if e in KILL_EVENTS)
            _references[name] = Reference(
                result["text"],
                output_text(result["text"]),
                tuple(sorted(ran)),
                tuple(sorted(n.key for n in state.nested)),
                dict(points),
            )
        return _references[name]


@pytest.fixture(name="uninterrupted")
def uninterrupted_fixture(tmp_path_factory, monkeypatch, tmp_path):
    isolated(monkeypatch, tmp_path)
    base = tmp_path_factory.mktemp("codemode-stress-reference")
    return lambda name: reference(name, base)


# -- SQLite: SIGKILLs and reopens ---------------------------------------------------------------


@needs_runtime
@pytest.mark.parametrize("seed", range(SEEDS))
@pytest.mark.parametrize("script", sorted(SCRIPTS))
def test_sigkills_at_seeded_points_end_with_the_uninterrupted_output(
    tmp_path, uninterrupted, script, seed
):
    label = f"codemode replay stress: script={script} seed={seed}"
    print(label)
    ref = uninterrupted(script)
    points = schedule(script)
    # The schedule is the uninterrupted run's; 30 seeds cover all of it.
    for kind in ("admission", "delivered", "result"):
        assert ref.points[kind] == POINTS[script][kind], ref
    # Each count commit of the sequential script gates its next call, so its
    # journal commits are fixed; the others may share a commit between a
    # result and a count that arrive together.
    journal = POINTS[script]["journal"]
    low = journal if script == "sequential" else journal - JOURNAL_SLACK
    assert low <= ref.points.get("journal", 0) <= journal, ref
    assert 10 <= len(points) <= SEEDS
    rng = random.Random(f"{script}:{seed}")
    path = tmp_path / "session.sqlite"
    extra: Counter[str] = Counter()
    kills: list[Point | None] = []
    for attempt in range(MAX_ATTEMPTS):
        before = read_state(path) if path.exists() else None
        decided = before is not None and "result" in (before.run or {})
        kill: Point | None
        if attempt == 0:
            kill = points[seed % len(points)]
        elif decided or attempt == MAX_ATTEMPTS - 1 or rng.random() >= KILL_AGAIN:
            kill = None
        else:
            kill = rng.choice(points)
        ran_before = len(runs(tmp_path))
        killed = run_attempt(tmp_path, attempt, kill, SCRIPTS[script])
        where = f"{label} attempt={attempt} kills={kills + [kill]}"
        events = trace_of(tmp_path, attempt)
        ran_now = runs(tmp_path)[ran_before:]
        if before is not None and before.rerun:
            assert_barrier_first(events, before.found, where)
            again = set(ran_now) & {json.dumps(v) for v in before.answered()}
            assert not again, f"{where}: answered calls ran again: {again}"
        if kill is not None:
            # A scheduled kill happens: at its point, or at the outcome's
            # commit when the attempt passed fewer points of that kind. A
            # run may batch its journal commits otherwise; a rerun admits
            # only the calls it launches (a held call that reattaches to an
            # earlier key reports an admission too), journals only what is
            # new, and delivers the replayed results again, so where its
            # points fall differs from the first attempt's. The first
            # attempt runs the whole script, so only its journal points may
            # move.
            assert killed, where
            (marker,) = [value for event, value in events if event == "killed"]
            passed = sum(1 for event, _value in events if event == kill[0])
            assert tuple(marker) == kill or (
                marker[0] == "result"
                and passed < kill[1]
                and (attempt > 0 or kill[0] == "journal")
            ), f"{where}: killed at {marker} after {passed} {kill[0]} events"
        if not killed:
            break
        kills.append(kill)
        after = read_state(path)
        assert_once_per_key(after.nested, where)
        # A tool this attempt started and the kill left running may run
        # again on the reopen (``echo`` is replay-safe).
        started = Counter(ran_now)
        for n in after.nested:
            if not n.terminal and started[json.dumps(n.value)]:
                extra[json.dumps(n.value)] += 1
    else:
        raise AssertionError(f"{label}: the last attempt was killed")
    result = json.loads((tmp_path / f"result-{attempt}.json").read_text())
    assert result["isError"] is False, f"{label}: {result['text']}"
    assert output_text(result["text"]) == ref.output, label
    # The call's documents retired with it; its nested calls stay.
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        nested = nested_of(session)
    finally:
        session.close(timeout=10)
    assert_once_per_key(nested, label)
    assert tuple(sorted(n.key for n in nested)) == ref.keys, label
    assert all(n.terminal for n in nested), label
    assert_runs(runs(tmp_path), list(ref.runs), extra, label)


# -- Memory: the rerun in process ----------------------------------------------------------------


@needs_runtime
@pytest.mark.parametrize("seed", range(MEMORY_SEEDS))
@pytest.mark.parametrize("script", sorted(SCRIPTS))
def test_an_in_process_rerun_on_memory_ends_with_the_uninterrupted_output(
    tmp_path, monkeypatch, uninterrupted, script, seed
):
    label = f"codemode replay stress (memory): script={script} seed={seed}"
    print(label)
    ref = uninterrupted(script)
    rng = random.Random(f"memory:{script}:{seed}")
    # A delivery or an admission, whose occurrences do not depend on how
    # the run batches its journal commits, so every seed cuts; journal
    # cuts in process are DE36a's and DE36b's (``entries_after``), and
    # after the outcome's commit an attempt returns it (the SQLite test
    # has that cut).
    point = rng.choice(
        [p for p in schedule(script) if p[0] in ("delivered", "admission")]
    )
    pin_stress_clock(monkeypatch.setattr)
    seen: Counter[str] = Counter()

    def cut(event: str, _value: Any) -> bool:
        seen[event] += 1
        return (event, seen[event]) == point

    found: dict[str, Any] = {}

    def between(api: Any) -> None:
        async def read(tx: Any) -> Any:
            return (await tx.doc(JOURNAL_DOC)).snapshot().thaw()

        found["journal"] = api.commit(read)

    rig = Rig("memory", tmp_path, monkeypatch)
    try:
        port = Attempts(tmp_path, cut, between)
        result = rig.run(SCRIPTS[script], port)
        assert port.first_cut, label
        assert not result.is_error, f"{label}: {result.content.value}"
        assert output_of(result) == ref.output, label
        nested = nested_of(rig.session)
        assert_once_per_key(nested, label)
        assert tuple(sorted(n.key for n in nested)) == ref.keys, label
        # The host closing ends no child in process: each runs once.
        assert sorted(runs(tmp_path)) == list(ref.runs), label
        journal = found["journal"] or {}
        rerun = [(e, v) for p, e, v in port.events if p == "rerun"]
        assert_barrier_first(
            [(e, list(v) if e == "idle" else v) for e, v in rerun],
            len(journal.get("entries", [])),
            label,
        )
    finally:
        for session in rig.sessions:
            session.close(timeout=10)
