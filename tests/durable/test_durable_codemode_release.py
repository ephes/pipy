"""DE36b: release on a durable codemode rerun.

``docs/specs/2026-12-08-durable-de36-slices.md`` decisions 6 and 7: a
rerun releases its held calls once the replay caught up (the
acknowledgement of its last replayed result) or, without journal entries,
at its first run's acknowledgement; before any of them launches, every held
call is checked against the call an earlier attempt admitted under its key
(``earlier``, one read with ``admitted_call``), and the first mismatch
diverges with Pi's text. Held calls that match launch with their key and
reattach to the earlier call; the rerun then goes on live. The interim
refusals of DE35b and DE36a are gone.

Pi durable 1.5.0 (pin ``f9a26365``) ``src/codemode/codemode.ts``
(``onIdle``, ``release``, ``earlier``, ``launch``) and
``test/codemode.test.ts``'s cases "resumes a script after a restart
without running its finished calls again", "records a count the live run
never recorded as soon as a replay acknowledges it", "checks a rerun's
calls against an earlier attempt's before admitting any later call", "ends
the call when a rerun's first run makes fewer calls than an earlier attempt
admitted" and "ends the call when a resumed script makes a call an earlier
attempt admitted with other arguments".

Memory and SQLite through ``test_durable_codemode_replay.py``'s in-process
rerun harness; SQLite reruns after a SIGKILL and a reopen are in
``test_durable_codemode_tool.py`` and the ``codemode-journal-v1`` cuts.
"""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from typing import Any

import pytest
import test_durable_codemode_replay as replay
from test_durable_codemode_replay import (
    THREE,
    Attempts,
    Cut,
    Rig,
    diverged,
    edit,
    entries_after,
    output_of,
    store_texts,
    stored_docs,
)
from test_durable_codemode_tool import (
    ECHO_SCHEMA,
    needs_runtime,
    nested_keys,
    runs,
    tool_of,
    tool_rows,
)
from test_tool_boundaries import isolated

from pipy_harness.native.durable import codemode_journal
from pipy_harness.native.durable.codemode_journal import CodemodeCall
from pipy_harness.native.durable.registry import Extension
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

WAIT = 30.0


class Gate:
    """Waits until the test opens it (or its call is cancelled), recording
    each run's ``v`` in ``gate.runs``; ``started(v)`` runs as it starts."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.opened = threading.Event()
        self.started: list[Any] = []
        self.on_start: Any = None
        self.definition = ToolDefinition(
            "gate", "Wait until opened", ECHO_SCHEMA, schema_mode="foreign"
        )

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        value = request.arguments.get("v")
        with open(self.root / "gate.runs", "a") as out:
            out.write(json.dumps(value) + "\n")
        self.started.append(value)
        if self.on_start is not None:
            self.on_start(value)
        while not self.opened.wait(0.01):
            if context.cancel_event.is_set():
                return ToolExecutionResult(
                    request.tool_request_id,
                    "gate cancelled",
                    is_error=True,
                    provider_correlation_id=request.provider_correlation_id,
                )
        return ToolExecutionResult(
            request.tool_request_id,
            f"gate {json.dumps(value)}",
            provider_correlation_id=request.provider_correlation_id,
        )


def gate_runs(root: Path) -> list[str]:
    path = Path(root) / "gate.runs"
    return path.read_text().splitlines() if path.exists() else []


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture(name="gate")
def gate_fixture(tmp_path: Path) -> Gate:
    return Gate(tmp_path)


@pytest.fixture(name="rig")
def rig_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backend: str, gate: Gate
):
    isolated(monkeypatch, tmp_path)
    rig = Rig(backend, tmp_path, monkeypatch)
    real_start_of = codemode_journal._start_of

    def start_of(*args: Any, **kwargs: Any) -> dict[str, Any]:
        start = real_start_of(*args, **kwargs)
        start["store"] = store_texts(rig.store)
        return start

    monkeypatch.setattr(codemode_journal, "_start_of", start_of)
    real_registry = replay.registry_of

    def registry_of(root: Path, port: Attempts) -> Any:
        value = real_registry(root, port)
        value.install(Extension("tool:gate", tools=(tool_of(gate),)))
        return value

    monkeypatch.setattr(replay, "registry_of", registry_of)
    yield rig
    gate.opened.set()
    for session in rig.sessions:
        session.close(timeout=10)


def cut_now(port: Attempts) -> None:
    """Cut the attempt under way from any thread, as ``Attempts.observe``
    does on the attempt's loop: the host closes, nothing is stored."""
    current = port.current
    assert current is not None and current._loop is not None

    def cut() -> None:
        port.first_cut = True
        current._setup.cancel.set()
        current._fail(Cut())

    current._loop.call_soon_threadsafe(cut)


def admitted_both(*ids: int) -> Any:
    """Cut once every launch in ``ids`` passed its admission."""
    passed: set[int] = set()

    def cut(event: str, value: Any) -> bool:
        if event == "admission":
            passed.add(value)
        return passed >= set(ids)

    return cut


def assert_one_gate_at_most(root: Path) -> None:
    """The first attempt's two calls run in turn and the gate never opens:
    the one admitted first (either: the launches admit in either order) may
    start, before or after the cut, until the divergence's commit ends it;
    the other never does (review round 1)."""
    assert len(gate_runs(root)) <= 1


def key_tasks(rig: Rig) -> dict[str, int]:
    return {
        row["input"]["key"]: row["id"]
        for row in tool_rows(rig.session)
        if row["input"].get("kind") == "nested"
    }


def never(_event: str, _value: Any) -> bool:
    return False


# -- Pi's restart case -------------------------------------------------------------------

RESTART = """\
a = tools.echo({"v": "a"})
held = tools.gate({"v": "h"})
b = tools.echo({"v": "b"})
text(f"{a} {held} {b}")
"""


@needs_runtime
def test_a_rerun_releases_reattaches_the_held_call_and_goes_live(rig, tmp_path, gate):
    """``echo a``, then the gate (cut while it runs: admitted under ``c2``,
    not journaled), then ``echo b``: the rerun replays ``echo a``, releases,
    launches the gate under ``c2`` (reattached, not admitted again) and goes
    live for ``echo b``; each tool ran once per call."""
    seen: dict[str, Any] = {}
    port = Attempts(tmp_path, never)

    def on_start(_value: Any) -> None:
        if port.phase == "first":
            cut_now(port)

    gate.on_start = on_start

    def between(api: Any) -> None:
        seen["docs"] = stored_docs(api)
        seen["keys"] = key_tasks(rig)

    def rerun_hook(event: str, value: Any) -> None:
        if event == "launch" and value == 2:
            gate.opened.set()

    port.between = between
    port.rerun_hook = rerun_hook
    result = rig.run(RESTART, port)
    assert not result.is_error, result.content.value
    assert output_of(result) == 'echo a gate "h" echo b'
    found = seen["docs"]["journal"]
    assert [entry["id"] for entry in found["entries"]] == [1]
    assert found["entries"][0]["issuedAfter"] == 2
    assert sorted(seen["keys"]) == ["c1", "c2"]
    # The gate's key names the call the first attempt admitted.
    assert key_tasks(rig) == {**seen["keys"], "c3": key_tasks(rig)["c3"]}
    assert nested_keys(rig.session) == ["c1", "c2", "c3"]
    assert runs(tmp_path) == ['"a"', '"b"']
    assert gate_runs(tmp_path) == ['"h"']
    assert port.of("rerun", "delivered") == [(1, 1), (2, 2), (3, 3)]
    assert port.of("rerun", "launch") == [2, 3]
    (stored,) = port.of("rerun", "result")
    assert stored["isError"] is False


# -- a rerun without journal entries -----------------------------------------------------

PAIR = """\
a = tools.gate.submit({"v": load("v")})
b = tools.gate.submit({"v": 2}) if load("two") else None
text(f"{a.result()} {b.result() if b else '-'}")
"""


@needs_runtime
@pytest.mark.parametrize("variant", ["resume", "fewer", "other"])
def test_a_rerun_without_entries_releases_at_its_first_acknowledgement(
    rig, tmp_path, gate, variant
):
    """Cut after the first run's count commit with both calls admitted (no
    result journaled): the rerun releases at its ``seq`` 0 acknowledgement
    and reattaches both keys; a first run with one call fewer diverges at
    the count, one whose call 1 has other arguments at release; neither
    launches anything."""
    rig.store.update({"v": 1, "two": True})
    seen: dict[str, Any] = {}

    def change(run: dict[str, Any], journal: dict[str, Any]) -> None:
        assert journal["firstIssued"] == 2 and journal["entries"] == []
        if variant == "fewer":
            run["start"]["store"] = store_texts({"v": 1, "two": False})
        elif variant == "other":
            run["start"]["store"] = store_texts({"v": 5, "two": True})

    def between(api: Any) -> None:
        edit(change)(api)
        seen["keys"] = key_tasks(rig)

    def rerun_hook(event: str, value: Any) -> None:
        if event == "launch":
            gate.opened.set()

    port = Attempts(tmp_path, admitted_both(1, 2), between)
    port.rerun_hook = rerun_hook
    result = rig.run(PAIR, port)
    assert sorted(seen["keys"]) == ["c1", "c2"]
    assert key_tasks(rig) == seen["keys"]
    if variant == "resume":
        assert not result.is_error, result.content.value
        assert output_of(result) == "gate 1 gate 2"
        assert port.of("rerun", "launch") == [1, 2]
        assert sorted(gate_runs(tmp_path)) == ["1", "2"]
        return
    assert result.is_error
    assert result.content.value == diverged(
        "its first run made 1 calls, where it had made 2"
        if variant == "fewer"
        else 'call 1 is tools.gate({"v":5}), but was tools.gate({"v":1})'
    )
    assert port.of("rerun", "launch") == []
    assert_one_gate_at_most(tmp_path)


@needs_runtime
def test_a_rerun_without_entries_checks_its_calls_before_any_later_one(rig, tmp_path):
    """Pi: with ``k`` set, call 1 has other arguments and call 2 is a new
    one; the first run already made more calls than before and diverges at
    the count; no key is admitted."""
    rig.store["k"] = None
    code = """\
k = load("k")
a = tools.echo.submit({"v": k or "a"})
if k:
    tools.echo.submit({"v": "new"})
a.result()
"""

    def change(run: dict[str, Any], journal: dict[str, Any]) -> None:
        run["start"]["store"] = store_texts({"k": "x"})
        journal["entries"] = []

    port = Attempts(tmp_path, entries_after(1), edit(change))
    result = rig.run(code, port)
    assert result.content.value == diverged(
        "its first run made 2 calls, where it had made 1"
    )
    assert nested_keys(rig.session) == ["c1"]
    assert runs(tmp_path) == ['"a"']
    assert port.of("rerun", "launch") == []


@needs_runtime
def test_a_rerun_making_a_call_admitted_with_other_arguments_diverges(rig, tmp_path):
    """Pi: as if the restart came before the first journal commit (entries
    removed), call 1 now has other arguments: the rerun diverges at
    release with Pi's text, and the earlier ``echo`` ran once."""
    code = 'tools.echo({"v": load("k") or "a"})\ntools.gate({"v": 1})\n'
    rig.store["k"] = None

    def change(run: dict[str, Any], journal: dict[str, Any]) -> None:
        run["start"]["store"] = store_texts({"k": "other"})
        journal["entries"] = []

    port = Attempts(tmp_path, entries_after(1), edit(change))
    result = rig.run(code, port)
    assert result.content.value == diverged(
        'call 1 is tools.echo({"v":"other"}), but was tools.echo({"v":"a"})'
    )
    assert runs(tmp_path) == ['"a"']
    assert port.of("rerun", "launch") == []


# -- live after the replay ------------------------------------------------------------------


@needs_runtime
def test_a_count_recorded_on_replay_then_live_and_a_second_restart(rig, tmp_path):
    """The count after result 1 was never recorded: the replay records it
    once it acknowledges it, goes live for call 3, is cut after call 3's
    journal commit, and a third attempt replays all three and finishes."""

    def change(_run: dict[str, Any], journal: dict[str, Any]) -> None:
        assert journal["entries"][0]["issuedAfter"] == 2
        del journal["entries"][0]["issuedAfter"]

    middle: list[dict[str, Any]] = []
    port = Attempts(
        tmp_path,
        entries_after(2),
        edit(change),
        third=lambda api: middle.append(stored_docs(api)),
    )

    def rerun_hook(event: str, value: Any) -> None:
        if event == "journal" and len(value["entries"]) == 3:
            assert port.current is not None
            port.current._setup.cancel.set()
            port.current._fail(Cut())

    port.rerun_hook = rerun_hook
    result = rig.run(THREE, port)
    assert isinstance(port.interrupted, Cut)
    first, *_rest = port.of("rerun", "journal")
    # The counts the replay acknowledged, before anything went live.
    assert [(e["id"], e.get("issuedAfter")) for e in first["entries"]] == [
        (1, 2),
        (2, 3),
    ]
    assert port.of("rerun", "launch") == [3]
    (docs,) = middle
    assert "result" not in docs["run"]
    assert [e["id"] for e in docs["journal"]["entries"]] == [1, 2, 3]
    assert not result.is_error, result.content.value
    assert output_of(result) == "echo 1 echo 2 echo 3"
    assert runs(tmp_path) == ["1", "2", "3"]
    assert nested_keys(rig.session) == ["c1", "c2", "c3"]
    assert port.of("third", "launch") == []
    assert port.of("third", "delivered") == [(1, 1), (2, 2), (3, 3)]


# -- one equality ---------------------------------------------------------------------------

EQUALITY = """\
def args(how):
    if how == "order":
        return {"v": {"y": 2, "x": 1}}
    if how == "float":
        return {"v": {"x": 1.0, "y": 2}}
    return {"v": {"x": 1, "y": 2}}
a = tools.gate.submit(args(load("a")))
b = tools.gate.submit(args(load("b")))
text(f"{a.result()} {b.result()}")
"""


@needs_runtime
@pytest.mark.parametrize("which", ["a", "b"])
@pytest.mark.parametrize("how", ["order", "float"])
def test_a_held_call_differing_only_in_json_spelling_diverges(
    rig, tmp_path, gate, which, how
):
    """The executor's equality (decision 5): key order and ``1.0`` for
    ``1`` diverge at release; a mismatch in the second of two held calls
    launches neither (no task admitted, the first's tool not run again)."""
    rig.store.update({"a": "same", "b": "same"})
    seen: dict[str, Any] = {}

    def change(run: dict[str, Any], _journal: dict[str, Any]) -> None:
        run["start"]["store"] = store_texts({"a": "same", "b": "same", which: how})

    def between(api: Any) -> None:
        edit(change)(api)
        seen["keys"] = key_tasks(rig)

    port = Attempts(tmp_path, admitted_both(1, 2), between)
    result = rig.run(EQUALITY, port)
    spelled = '{"v":{"y":2,"x":1}}' if how == "order" else '{"v":{"x":1.0,"y":2}}'
    assert result.content.value == diverged(
        f"call {1 if which == 'a' else 2} is tools.gate({spelled}), "
        'but was tools.gate({"v":{"x":1,"y":2}})'
    )
    assert port.of("rerun", "launch") == []
    assert key_tasks(rig) == seen["keys"]
    assert_one_gate_at_most(tmp_path)


# -- what the attempt checks before a launch ------------------------------------------------


@needs_runtime
def test_earlier_reads_every_held_key_in_one_commit(rig, tmp_path, gate, monkeypatch):
    """Decision 6: one read commit for all held calls, before any launch."""
    rig.store.update({"v": 1, "two": True})
    reads: list[tuple[str, Any]] = []
    real = codemode_journal.admitted_call

    async def admitted_call(tx: Any, key: str, call_id: str, **kwargs: Any) -> Any:
        if kwargs.get("settled") is False:
            reads.append((key, tx))
        return await real(tx, key, call_id, **kwargs)

    monkeypatch.setattr(codemode_journal, "admitted_call", admitted_call)

    def rerun_hook(event: str, _value: Any) -> None:
        if event == "launch":
            assert [key for key, _tx in reads] == ["c1", "c2"]
            gate.opened.set()

    port = Attempts(tmp_path, admitted_both(1, 2))
    port.rerun_hook = rerun_hook
    result = rig.run(PAIR, port)
    assert not result.is_error, result.content.value
    assert [key for key, _tx in reads] == ["c1", "c2"]
    # The transactions are kept alive by ``reads``: one object, one commit.
    assert len({id(tx) for _key, tx in reads}) == 1


# -- a release the run's end overtakes (review round 1) ----------------------------------


def detached_call(commit: Any) -> CodemodeCall:
    """An attempt of a rerun outside any session, for its release alone."""
    from pipy_harness.native.codemode.deterministic import HostCall
    from pipy_harness.native.codemode.outcome import ScriptLimits
    from pipy_harness.native.durable.codemode_journal import CodemodeCallSetup

    def execute(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("nothing launches")

    call = CodemodeCall(
        CodemodeCallSetup(
            commit=commit,
            execute=execute,
            record={},
            cancel=threading.Event(),
            limits=ScriptLimits(),
            paths=None,
            call_id="t",
        )
    )
    call._rerun = True
    call._held = [HostCall(1, "tool", "echo", {"v": 1})]
    return call


@pytest.mark.parametrize("when", ["before the read", "during the read"])
def test_a_release_overtaken_by_the_stop_reads_nothing_and_fails_nothing(when):
    """A stop between ``_release`` and its task starts no read; a read that
    fails after the stop does not replace the run's outcome with the fixed
    internal error."""
    reads: list[Any] = []

    def commit(change: Any) -> Any:
        reads.append(change)
        call._stop.set()
        raise RuntimeError("the read failed")

    call = detached_call(commit)

    async def main() -> None:
        call._loop = asyncio.get_running_loop()
        call._release()
        if when == "before the read":
            call._stop.set()
        await call._settle_tasks()

    asyncio.run(main())
    assert len(reads) == (0 if when == "before the read" else 1)
    assert call._failure is None and call._ended is None
    assert not call._released


# -- no interim -----------------------------------------------------------------------------


def test_the_interim_refusals_are_gone():
    root = Path(__file__).resolve().parents[2]
    source = (root / "src/pipy_harness/native/durable/codemode_journal.py").read_text()
    for text in (
        "resuming a script is not supported yet",
        "cannot resume past its journal yet",
        "INTERRUPTED",
        "REPLAY_INTERIM",
    ):
        assert text not in source
    assert not hasattr(codemode_journal, "INTERRUPTED")
    assert not hasattr(codemode_journal, "REPLAY_INTERIM")
