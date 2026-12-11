"""DE35c: the native trace fixture ``codemode-journal-v1``.

``tests/fixtures/durable/codemode-journal-v1.expected.json`` pins, for one
start (Pi's ``STARTED_AT``, seed 1), what a durable codemode call does:

- ``probes``: the DE35a determinism probes (clocks, randomness, hashing,
  iteration, imports, the input globals) of a deterministic run whose results
  the host delivers in call order, with its calls, idles and fingerprint;
- ``durable/<scenario>``: the DE35b traces of the durable ``codemode`` tool's
  first attempt on Memory and on SQLite (both must equal the one value): the
  pinned start with its fingerprint, the calls, idles, launches and
  deliveries, the stored journal, the nested-call keys, the tool runs, the
  stored outcome (DE37: Pi's layout, ``details.calls``, an image and a cut
  output), the conversation's ``pi.codemode.store`` values after the
  receipt and the files in the call's output directory (DE37d);
- ``cut/<cut>``: the SQLite session a SIGKILLed host left (the hook blocks
  after the kill) and the stored result its rerun ends with: since DE36b a
  rerun replays its journal entries, releases the calls it holds and goes
  on live to the uninterrupted outcome.

The call's clock is a counter (``startedAt``, then one second per reading)
and its seed is fixed, so every value is the same on every run, backend and
supported host Python (3.11–3.15) with the pinned guest; the fingerprint's
wasmtime version is kept to its major version and the result layout's wall
time (real time) and the output directory (a temp directory of the local
environment) are masked. The fixture is native: Pi's
durable code mode runs JavaScript, so its traces are not Pi's; the manifest
``codemode-journal-v1.manifest.json`` pins the Pi sources it follows, the
native closure and the declared differences to Pi (decision 30).

To rewrite the fixture after an intended change, run this file serially with
``PIPY_CODEMODE_JOURNAL_FIXTURE=write`` (``-p no:xdist``), run it again
without the variable on both backends, and rehash the manifests.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from codemode_driver import REAL_RUNTIME
from test_durable_codemode_tool import (
    SEQUENTIAL,
    Observed,
    codemode_host,
    codemode_result,
    needs_runtime,
    nested_keys,
    read_cut,
    resume,
    runs,
)
from test_tool_boundaries import isolated

from pipy_harness.native.codemode.deterministic import HostCall, Outcome, start_script
from pipy_harness.native.codemode.outcome import ScriptLimits, ScriptTool
from pipy_harness.native.codemode.runtime import RUNTIME_PIN, CodemodePaths
from pipy_harness.native.durable import codemode_journal
from pipy_harness.native.durable.codemode_docs import STORE_DOC, result_text
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = Path(__file__).parent
FIXTURES = ROOT / "tests/fixtures/durable"
EXPECTED = FIXTURES / "codemode-journal-v1.expected.json"
MANIFEST = FIXTURES / "codemode-journal-v1.manifest.json"
WRITE = os.environ.get("PIPY_CODEMODE_JOURNAL_FIXTURE") == "write"

# 2026-01-15T10:00:00Z, Pi's STARTED_AT; the seed of the DE35a probes.
STARTED_AT = 1_768_471_200_000
SEED = 1
WAIT = 60.0
# A 2x2 PNG (``coding_images_support.png(2, 2)``) for the image scenario.
PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAYAAABytg0kAAAAE0lEQVR4nGNg+M/w/z8DiGSAMABGy"
    "wf5vAzRRQAAAABJRU5ErkJggg=="
)

PIN = "f9a26365568127461c47a07a37dcb42c140a3ac5"
SOURCES = {
    "packages/codemode/src/runtime/execution.ts",
    "packages/codemode/src/runtime/protocol.ts",
    "packages/codemode/src/runtime/vm.ts",
    "packages/codemode/src/types.ts",
    "packages/codemode/test/deterministic.test.ts",
    "packages/durable/src/codemode/codemode.ts",
    "packages/durable/src/codemode/output.ts",
    "packages/durable/test/codemode.test.ts",
}
CLOSURE = {
    "src/pipy_harness/native/catalog_types.py",
    "src/pipy_harness/native/codemode/deterministic.py",
    "src/pipy_harness/native/codemode/host.py",
    "src/pipy_harness/native/codemode/host_globals.py",
    "src/pipy_harness/native/codemode/outcome.py",
    "src/pipy_harness/native/codemode/prelude.py",
    "src/pipy_harness/native/codemode/result.py",
    "src/pipy_harness/native/codemode/runtime.py",
    "src/pipy_harness/native/codemode/worker.py",
    "src/pipy_harness/native/durable/codemode_discovery.py",
    "src/pipy_harness/native/durable/codemode_docs.py",
    "src/pipy_harness/native/durable/codemode_journal.py",
    "src/pipy_harness/native/durable/codemode_model_tools.py",
    "src/pipy_harness/native/durable/codemode_models.py",
    "src/pipy_harness/native/durable/codemode_output.py",
    "src/pipy_harness/native/durable/codemode_tool.py",
    "src/pipy_harness/native/durable/tool_nested.py",
    "tests/durable/test_codemode_journal_fixture.py",
    "tests/durable/test_durable_codemode_tool.py",
    "tests/fixtures/durable/codemode-journal-v1.expected.json",
}
DIFFERENCES = {
    "guest-language",
    "fingerprint",
    "random-stream",
    "start-clock",
    "weak-references",
    "declared-limits",
    "globals-keyword-arguments",
    "module-version",
    "store-text-form",
    "store-at-receipt",
    "ordinary-store",
    "output-bound",
    "output-layout",
    "error-property-spelling",
    "call-rows",
    "nested-calls-in-turn",
    "model-globals",
}


# -- the fixture ------------------------------------------------------------------------


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


_write_lock = threading.Lock()


def check(name: str, value: Any) -> None:
    """``value`` is the fixture's ``scenarios[name]`` (or becomes it in
    write mode). JSON round trip first: the fixture holds JSON."""

    value = _without_wall_time(json.loads(json.dumps(value)))
    if WRITE:
        with _write_lock:
            data: dict[str, Any] = (
                _load(EXPECTED)
                if EXPECTED.exists()
                else {
                    "schema_version": 1,
                    "startedAt": STARTED_AT,
                    "seed": SEED,
                    "scenarios": {},
                }
            )
            data["scenarios"][name] = value
            data["scenarios"] = dict(sorted(data["scenarios"].items()))
            EXPECTED.write_text(
                json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
        return
    expected = _load(EXPECTED)
    assert (expected["startedAt"], expected["seed"]) == (STARTED_AT, SEED)
    assert value == expected["scenarios"][name]


_WALL_TIME = re.compile(r"Wall time [0-9.]+ seconds")


def _without_wall_time(value: Any) -> Any:
    """The result layout's wall time and a call row's ``durationMs``
    (DE37b) are the host's real time; they are the values of a stored
    outcome that differ between runs."""

    if isinstance(value, str):
        return _WALL_TIME.sub("Wall time <seconds> seconds", value)
    if isinstance(value, list):
        return [_without_wall_time(item) for item in value]
    if isinstance(value, dict):
        return {
            key: "<ms>" if key == "durationMs" else _without_wall_time(item)
            for key, item in value.items()
        }
    return value


_WASMTIME = re.compile(r"wasmtime (\d+)\.[0-9][^,]*")


def fingerprint(value: str) -> str:
    """The fingerprint with the wasmtime version kept to its major version:
    the lock pins it, ``wasmtime>=49,<50`` allows any 49.x."""

    return _WASMTIME.sub(r"wasmtime \1.x", value)


def started(start: dict[str, Any]) -> dict[str, Any]:
    value = json.loads(json.dumps(start))
    if "fingerprint" in value:
        value["fingerprint"] = fingerprint(value["fingerprint"])
    return value


class Clock:
    """The call's clock: ``startedAt``, then one second later per reading."""

    def __init__(self) -> None:
        self.readings = 0
        self.lock = threading.Lock()

    def __call__(self) -> int:
        with self.lock:
            value = STARTED_AT + 1000 * self.readings
            self.readings += 1
            return value


def pin_clock_and_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(codemode_journal, "_now", Clock())
    monkeypatch.setattr(
        codemode_journal, "secrets", SimpleNamespace(randbits=lambda _bits: SEED)
    )


def test_the_fixture_lists_every_scenario():
    if WRITE:
        pytest.skip("write mode")
    names = set(_load(EXPECTED)["scenarios"])
    assert names == (
        {"probes"}
        | {f"durable/{name}" for name in SCENARIOS}
        | {f"cut/{name}" for name in CUTS}
    )


# -- the manifest -------------------------------------------------------------------------


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_manifest_is_closed_and_current():
    """The manifest pins Pi's sources at the reference commit, the native
    closure by content and the declared differences to Pi; a changed closure
    file needs the fixture rerun and a rehash."""

    manifest = _load(MANIFEST)
    assert manifest["schema_version"] == 1
    assert manifest["reference_commit"] == PIN
    assert set(manifest["sources"]) == SOURCES
    assert set(manifest["closure"]) == CLOSURE
    drift = {
        path: digest
        for path, digest in manifest["closure"].items()
        if _sha(ROOT / path) != digest
    }
    assert drift == {}, "codemode-journal-v1 closure drift: rerun and rehash"
    differences = manifest["declared_differences"]
    ids = [d["id"] for d in differences]
    assert len(ids) == len(set(ids)) and set(ids) == DIFFERENCES
    for difference in differences:
        assert set(difference) == {"id", "pi", "native", "owner"}, difference
        assert difference["pi"]["source"] in SOURCES, difference
        assert difference["pi"]["text"] and difference["native"]
        assert re.fullmatch(
            r"(DE35 decisions? [0-9, –]+|DE3[678][a-d]?|DE25e)", difference["owner"]
        )


@pytest.mark.skipif(
    not os.environ.get("PIPY_PI_SOURCE"),
    reason="PIPY_PI_SOURCE (a Pi checkout with the pinned commit) is not set",
)
def test_the_pi_sources_are_the_pinned_ones():
    checkout = os.environ["PIPY_PI_SOURCE"]
    for path, digest in _load(MANIFEST)["sources"].items():
        data = subprocess.run(
            ["git", "-C", checkout, "show", f"{PIN}:{path}"],
            capture_output=True,
            check=True,
            timeout=60,
        ).stdout
        assert hashlib.sha256(data).hexdigest() == digest, path


# -- the DE35a probes -----------------------------------------------------------------------

PROBES = """
import collections, datetime, decimal, json, os, random, secrets, sys, time, uuid
clocks = [time.time(), time.time_ns(), time.monotonic(), time.perf_counter(),
          time.process_time(), datetime.datetime.now().isoformat(),
          datetime.datetime.now(datetime.timezone.utc).isoformat()]
randomness = [random.random(), os.urandom(8).hex(), str(uuid.uuid4()),
              secrets.token_hex(8), hash("x"), hash(b"y")]
objects = [object() for _ in range(32)]
by_id = {id(o): i for i, o in enumerate(objects)}
iteration = [list({"alpha", "beta", "gamma", "delta", "epsilon"}),
             [by_id[id(o)] for o in set(objects)], [id(o) % 4096 for o in objects[:4]]]
imports = sorted(sys.modules)
inputs = [ALL_TOOLS, load("k"), dir(tools)]
first = tools.echo(v=[clocks, randomness])
pending = [tools.echo.submit(v=n) for n in range(3)]
found = search_tools("echo")
values = [p.result() for p in pending]
after = [time.time(), time.monotonic(), random.random(),
         [by_id[id(o)] for o in set(objects)]]
text(json.dumps({"clocks": clocks, "randomness": randomness, "iteration": iteration,
                 "imports": imports, "inputs": inputs, "values": values,
                 "found": found, "after": after}))
"""


@pytest.fixture(name="paths")
def paths_fixture(tmp_path: Path) -> CodemodePaths:
    (tmp_path / "runtime").mkdir()
    (tmp_path / "runtime" / RUNTIME_PIN.dir_name).symlink_to(REAL_RUNTIME)
    return CodemodePaths(tmp_path)


@needs_runtime
def test_the_probes(paths):
    """The DE35a probes of a deterministic run answered in call order, each
    result at ``startedAt + 1000 * seq``."""

    calls: list[HostCall] = []
    idles: list[list[int]] = []
    prints: list[str] = []
    holder: list[Any] = []
    gate = threading.Event()
    lock = threading.Lock()

    def on_started(value: str) -> None:
        gate.wait(WAIT)
        prints.append(value)

    def on_call(host_call: HostCall) -> None:
        with lock:
            calls.append(host_call)
            seq = len(calls)
        answer: Outcome
        if host_call.target == "global":
            answer = Outcome.of([{"name": "echo", "description": "Echo"}])
        else:
            answer = Outcome.of(host_call.args)
        holder[0].deliver(seq, STARTED_AT + 1000 * seq, host_call.id, answer)

    def on_idle(seq: int, issued: int) -> None:
        with lock:
            idles.append([seq, issued])

    run = start_script(
        PROBES,
        started_at=STARTED_AT,
        seed=SEED,
        tools=(ScriptTool("echo"),),
        store={"k": [1, "two"]},
        limits=ScriptLimits(),
        on_started=on_started,
        on_call=on_call,
        on_idle=on_idle,
        paths=paths,
    )
    holder.append(run)
    gate.set()
    outcome = run.outcome.result(timeout=WAIT)
    assert outcome.ok, (outcome.error, outcome.diagnostics)
    (output,) = [str(item) for item in outcome.output]
    check(
        "probes",
        {
            "fingerprint": fingerprint(prints[0]),
            "calls": [[c.id, c.target, c.name, c.args] for c in calls],
            "idles": idles,
            "during": None
            if outcome.during is None
            else [outcome.during.seq, outcome.during.issued],
            "output": json.loads(output),
        },
    )


# -- the DE35b traces -----------------------------------------------------------------------


SCENARIOS: dict[str, str] = {
    # Pi "runs a script that calls tools as nested calls, and journals each
    # result before delivering it".
    "sequential": SEQUENTIAL,
    # Pi "journals globals with their results": the discovery globals, one
    # of them failing, numbered with the tool calls.
    "globals": (
        'found = search_tools("github echo", limit=1)\n'
        'shown = describe_namespace("github")\n'
        "try:\n"
        "    describe_tool(1)\n"
        "except ValueError as error:\n"
        "    print('refused', error)\n"
        'text([found, tools.mcp__github__echo({"v": 3}), len(shown) > 0])\n'
    ),
    # Pi "keeps the script's clock and randomness" (its first attempt): the
    # clock moves to each result's ``at``, randomness follows the seed.
    "clock-and-randomness": (
        "import random, time, uuid\n"
        "before = [time.time(), time.monotonic(), random.random(), str(uuid.uuid4())]\n"
        'tools.echo({"v": 1})\n'
        "middle = [time.time(), time.monotonic(), random.random()]\n"
        'tools.echo({"v": 2})\n'
        "text([before, middle, [time.time(), time.monotonic(), random.random()]])\n"
    ),
    # A failed tool call raises ToolError, a failed script is a stored error.
    "failing": (
        "try:\n"
        '    tools.echo({"v": "fail"})\n'
        "except ToolError as error:\n"
        "    print('caught', error)\n"
        'tools.echo({"v": 2})\n'
        'raise RuntimeError("the script gives up")\n'
    ),
    # A script that never waits journals nothing; the options line sets the
    # deadline and the output budget.
    "no-calls": (
        '// @options: {"max_output_tokens": 50, "timeout_ms": 60000}\n'
        "import random\n"
        "text(random.random())\n"
    ),
    # DE37d: a store write applied with the receipt, a call row, an image
    # saved and labelled, and text past a budget of 50 tokens cut, with the
    # whole text in ``output.txt``.
    "store-image-cut": (
        '// @options: {"max_output_tokens": 50}\n'
        "store('seen', {'calls': 1, 'ok': True})\n"
        "store('gone', None)\n"
        'text(tools.echo({"v": 1}))\n'
        f"image('data:image/png;base64,{PNG}')\n"
        "text('\\n'.join(f'line {n}' for n in range(200)))\n"
    ),
    # Arguments that are not durable JSON fail only the script's call.
    "refused-arguments": (
        "try:\n"
        '    tools.echo({"v": 2**53 + 1})\n'
        "except ToolError:\n"
        "    print('tool refused')\n"
        "try:\n"
        "    describe_tool(2**53 + 1)\n"
        "except ValueError:\n"
        "    print('global refused')\n"
        'text(tools.echo({"v": 1}))\n'
    ),
}


OUTPUT_DIR = "<outputDir>"


def output_dir(root: Path) -> Path | None:
    """The call's one output directory under ``root`` (a call creates at
    most one, DE37 decision 10), or ``None``; nothing else is there."""

    entries = sorted(root.iterdir())
    assert len(entries) <= 1, entries
    if not entries:
        return None
    (found,) = entries
    assert found.is_dir() and found.name.startswith("pi-codemode-"), found
    return found


def without_output_dir(value: Any, found: Path | None) -> Any:
    """``value`` with the call's output directory as ``<outputDir>``."""

    if found is None:
        return value
    if isinstance(value, str):
        return value.replace(str(found), OUTPUT_DIR)
    if isinstance(value, list):
        return [without_output_dir(item, found) for item in value]
    if isinstance(value, dict):
        return {key: without_output_dir(item, found) for key, item in value.items()}
    return value


def output_files(found: Path | None) -> dict[str, int]:
    """Every file in the output directory, by its path relative to it,
    with its size."""

    if found is None:
        return {}
    files = sorted(path for path in found.rglob("*") if not path.is_dir())
    return {
        f"{OUTPUT_DIR}/{path.relative_to(found).as_posix()}": path.stat().st_size
        for path in files
    }


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@needs_runtime
@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_the_durable_traces(tmp_path, monkeypatch, backend, scenario):
    isolated(monkeypatch, tmp_path)
    temp = tmp_path / "tmp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    pin_clock_and_seed(monkeypatch)
    seen = Observed()
    monkeypatch.setattr(codemode_journal, "_observe", seen)
    session = Session(
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
    )
    try:
        host = codemode_host(session, tmp_path, SCENARIOS[scenario])
        session._cache.env = lambda _target: LocalExecutionEnv(cwd=str(tmp_path))
        cid = host.create()
        host.submit(cid)
        result = codemode_result(session, cid)
        keys = nested_keys(session)
        store = session.snapshot(STORE_DOC, conversation_id=cid)
    finally:
        session.close(timeout=10)
    (start,) = seen.of("start")
    fingerprints = seen.of("fingerprint")
    journals = seen.of("journal")
    (stored,) = seen.of("result")
    assert result_text(stored) == result.content.value
    assert stored["isError"] is result.is_error
    found = output_dir(temp)
    check(
        f"durable/{scenario}",
        without_output_dir(
            {
                "start": started({**start, "fingerprint": fingerprints[0]}),
                "calls": [[c.id, c.target, c.name, c.args] for c in seen.of("call")],
                "idles": [list(idle) for idle in seen.of("idle")],
                "launches": seen.of("launch"),
                "delivered": [list(d) for d in seen.of("delivered")],
                "journal": journals[-1] if journals else None,
                "nestedKeys": keys,
                "runs": sorted(runs(tmp_path)),
                "result": stored,
                "store": None if store is None else store.value.thaw()["values"],
                "outputFiles": output_files(found),
            },
            found,
        ),
    )


# -- the SIGKILL cuts ------------------------------------------------------------------------

CUTS = ("admission", "journal", "delivered", "result")

CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]).parent))
root, cut, code = Path(sys.argv[2]), sys.argv[3], sys.argv[4]
from test_codemode_journal_fixture import Clock, SEED
from test_durable_codemode_tool import codemode_host
from pipy_harness.native.durable import codemode_journal
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # Stay here until the kernel delivers the signal.
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")

def observe(event, value):
    if cut == "admission" and event == "fingerprint":
        die()
    if cut == "journal" and event == "journal" and value["entries"]:
        die()
    if cut == "delivered" and event == "delivered":
        die()
    if cut == "result" and event == "result":
        die()

codemode_journal._now = Clock()
codemode_journal.secrets = SimpleNamespace(randbits=lambda _bits: SEED)
codemode_journal._observe = observe
session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
host = codemode_host(session, root, code)
host.submit(host.create())
raise AssertionError("the cut was not reached")
"""


@needs_runtime
@pytest.mark.parametrize("cut", CUTS)
def test_the_sigkill_cuts(tmp_path, monkeypatch, cut):
    """The DE35b cuts: after the fingerprint's commit before any admission,
    after the first result's journal commit before its delivery, after
    that delivery before the next count commit, after the outcome."""

    isolated(monkeypatch, tmp_path)
    child = subprocess.run(
        [sys.executable, "-c", CHILD, str(TESTS_DIR), str(tmp_path), cut, SEQUENTIAL],
        timeout=120,
        env={**os.environ},
        capture_output=True,
        text=True,
        check=False,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr[-4000:]
    with closing(sqlite3.connect(tmp_path / "session.sqlite")) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    run, journal, keys, status = read_cut(tmp_path / "session.sqlite")
    ran = runs(tmp_path)
    pin_clock_and_seed(monkeypatch)
    seen = Observed()
    monkeypatch.setattr(codemode_journal, "_observe", seen)
    result, keys_after = resume(tmp_path, SEQUENTIAL)
    check(
        f"cut/{cut}",
        {
            "run": {**run, "start": started(run["start"])},
            "journal": journal,
            "nestedKeys": keys,
            "status": status,
            "runs": ran,
            "rerun": {
                "text": result.content.value,
                "isError": result.is_error,
                "stored": seen.of("result"),
                "nestedKeys": keys_after,
                "runs": runs(tmp_path),
            },
        },
    )
