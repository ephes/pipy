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

The first kill of seed ``n`` is the ``(n mod E) + 1``-th of the ``E`` kill
points the uninterrupted run passes, so 30 seeds cover every point of each
script; later attempts are killed again or not as the seed's generator
says (one in three), the fourth never. The seed is printed and is part of the test id,
so a failure reproduces with ``-k``.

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
# The chance that an attempt after the first is killed again.
KILL_AGAIN = 1 / 3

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


def child_main(root: Path, attempt: int, kill_at: int, code: str) -> None:
    """One attempt in a host process of its own: the first creates the
    session and submits the call, a later one reopens it and lets its
    generation finish. ``kill_at`` > 0 SIGKILLs the process after the
    ``kill_at``-th kill point; each event is in ``trace-<attempt>.jsonl``
    before it can be the kill point."""

    trace = open(root / f"trace-{attempt}.jsonl", "a", encoding="utf-8")  # noqa: SIM115
    passed = 0

    def observe(event: str, value: Any) -> None:
        nonlocal passed
        trace.write(json.dumps([event, plain(event, value)]) + "\n")
        trace.flush()
        if event in KILL_EVENTS:
            passed += 1
            if passed == kill_at:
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
        json.dumps(
            {"text": result.content.value, "isError": result.is_error, "passed": passed}
        )
    )


CHILD = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]).parent))
from test_codemode_replay_stress import child_main
child_main(Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), sys.argv[5])
"""


def run_attempt(root: Path, attempt: int, kill_at: int, code: str) -> bool:
    """True when the attempt was killed, False when it finished."""
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD,
            str(TESTS_DIR),
            str(root),
            str(attempt),
            str(kill_at),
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
    kill_points: int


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
            assert not run_attempt(root, 0, 0, SCRIPTS[name])
            result = json.loads((root / "result-0.json").read_text())
            assert result["isError"] is False, result["text"]
            state = read_state(root / "session.sqlite")
            assert_once_per_key(state.nested, f"reference {name}")
            ran = runs(root)
            # Each call's value is unique, so a run names its key.
            assert len(ran) == len(set(ran)) == len(state.nested), ran
            _references[name] = Reference(
                result["text"],
                output_text(result["text"]),
                tuple(sorted(runs(root))),
                tuple(sorted(n.key for n in state.nested)),
                result["passed"],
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
    # 30 seeds cover every kill point of the script.
    assert 10 <= ref.kill_points <= SEEDS, ref
    rng = random.Random(f"{script}:{seed}")
    path = tmp_path / "session.sqlite"
    extra: Counter[str] = Counter()
    kills: list[int] = []
    for attempt in range(MAX_ATTEMPTS):
        if attempt == 0:
            kill_at = seed % ref.kill_points + 1
        elif attempt == MAX_ATTEMPTS - 1 or rng.random() >= KILL_AGAIN:
            kill_at = 0
        else:
            kill_at = rng.randint(1, ref.kill_points)
        before = read_state(path) if path.exists() else None
        ran_before = runs(tmp_path)
        killed = run_attempt(tmp_path, attempt, kill_at, SCRIPTS[script])
        where = f"{label} attempt={attempt} kills={kills + [kill_at]}"
        events = trace_of(tmp_path, attempt)
        if before is not None and before.rerun:
            assert_barrier_first(events, before.found, where)
            again = set(runs(tmp_path)[len(ran_before) :]) & {
                json.dumps(v) for v in before.answered()
            }
            assert not again, f"{where}: answered calls ran again: {again}"
        if not killed:
            break
        kills.append(kill_at)
        after = read_state(path)
        assert_once_per_key(after.nested, where)
        ran = Counter(runs(tmp_path))
        for n in after.nested:
            if not n.terminal and ran[json.dumps(n.value)]:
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
    # Not after the outcome's commit: an attempt that decided returns it,
    # and its rerun would only read it (the SQLite test has that cut).
    cut_at = rng.randint(1, ref.kill_points - 1)
    pin_stress_clock(monkeypatch.setattr)
    passed = 0

    def cut(event: str, _value: Any) -> bool:
        nonlocal passed
        if event in KILL_EVENTS and event != "result":
            passed += 1
        return passed == cut_at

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
