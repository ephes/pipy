"""B37: code mode parks while its script waits on parked calls (Pi 1.11).

Pi 1.12.0 (145f6b3a) ``codemode-park.test.ts``, ``codemode-park-deadline.test.ts``
and ``codemode-park-restart.test.ts``: the worker stops without an outcome, the
call waits for its nested calls with policy ``any``, and a wake replays the
script from its journal and delivers the calls that ended meanwhile in the order
they ended. Pi's deadline task is a deadline on the wait here.
"""

import asyncio
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from report_routes import report_routes_reset, route  # noqa: F401 - autouse
from test_durable_codemode_release import Gate
from test_durable_codemode_tool import (
    CodemodeToolOptions,
    Echo,
    Observed,
    codemode_extension,
    codemode_result,
    needs_runtime,
    observed_fixture,  # noqa: F401 - the module's seam
    runs,
    runtime_paths,
    tool_of,
)
from test_durable_tool_search import DONE, Host, call
from test_tool_boundaries import isolated
from test_tool_gates import APPROVAL, NO, YES, approvals
from test_tool_hooks import tool_hooks
from test_tool_parks import GO

from pipy_harness.native.codemode.host_globals import CodemodeGlobal
from pipy_harness.native.durable.live_tools import _status
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_parks import ToolPark

pytestmark = needs_runtime
MINUTE = 60_000


def waited(check: Any, what: str = "", limit: float = 240) -> Any:
    """Polls seldom: unpacking every row takes time from the script's calls. The
    limit only ends a hang: each worker compiles, slow on a busy machine."""
    end = time.monotonic() + limit
    while not (found := check()):
        assert time.monotonic() < end, what
        time.sleep(0.05)
    return found


class Parker(Echo):
    """Parks in its body until it is answered; notes its clean-ups."""

    def __init__(self, root: Path) -> None:
        super().__init__(root, "parker")
        self.cancels: list[Any] = []

    def invoke(self, request: Any, context: Any) -> Any:
        if context.api.read_signal(APPROVAL, "go") is None:
            return ToolPark(signals=[GO], checkpoint={"job": 7})
        return super().invoke(request, context)

    def cancel(self, _arguments: Any, context: Any) -> None:
        self.cancels.append(context.api.checkpoint)


class ParkHost(Host):
    """A host whose clock the test moves, with a script the model calls."""

    offset = 0.0

    def now(self) -> float:
        return time.time() * 1000 + self.offset

    def open(self) -> TaskScheduler:
        if self.scheduler is None:
            self.scheduler = TaskScheduler(
                self.session,
                [self.generation, self.tool],
                agent=self.source,
                now=self.now,
            )
            self.conversations.attach(self.scheduler)
            self.scheduler.open()
            self.scheduler.resume()
        return self.scheduler


class Rig:
    """``gated`` asks for an answer before it runs, ``echo`` runs at once,
    ``gate`` runs until opened, ``parker`` parks in its body."""

    def __init__(self, root: Path, storage: Any) -> None:
        self.root = root
        self.passes: list[str] = []
        self.errors: list[Exception] = []
        self.gate, self.parker = Gate(root), Parker(root)
        self.held = threading.Event()
        self.host: Any = None
        self.session = self.opened(storage)
        self.responses: list[Any] = []

    def opened(self, storage: Any) -> Session:
        """A session on the host's clock: it stamps the rows' times."""
        return Session(
            storage,
            now=lambda: self.host.now() if self.host else time.time() * 1000,
            on_report=route,
        )

    def start(self, code: str) -> "Rig":
        self.responses = [
            call("codemode", {"code": code}),
            DONE,
        ]
        self.host = self.hosted()
        self.cid = self.host.create()
        self.host.open()
        self.running = threading.Thread(target=self.submit, daemon=True)
        self.running.start()
        return self

    def submit(self) -> None:
        try:
            self.host.submit(self.cid)
        except Exception as error:  # noqa: BLE001 - a closed session ends the wait
            self.errors.append(error)

    def hosted(self) -> ParkHost:
        value: Registry[Any] = Registry()
        ports = (
            Echo(self.root),
            Echo(self.root, "gated"),
            self.gate,
            self.parker,
        )
        value.install(Extension("tools", tools=tuple(tool_of(port) for port in ports)))
        value.install(approvals(self.passes, only=lambda made: made.name == "gated"))
        value.install(
            codemode_extension(
                CodemodeToolOptions(
                    paths=runtime_paths(self.root),
                    globals=(CodemodeGlobal("hold", self.hold, True),),
                )
            )
        )
        return ParkHost(self.session, self.root, self.responses, value)

    def hold(self, _args: Any, _call: Any) -> str:
        assert self.held.wait(240)
        return "held"

    def reopen(self) -> None:
        """The next process on the same SQLite store."""
        self.session.close(timeout=10)
        self.running.join(20)
        path = str(self.root / "session.sqlite")
        offset = self.host.offset
        self.session = self.opened(open_sqlite_storage(path, mode="open"))
        self.host = self.hosted()
        self.host.offset = offset
        self.host.open()

    def rows(self) -> list[dict[str, Any]]:
        assert self.host.scheduler is not None
        return [r.to_tree() for r in self.host.scheduler.inspect()]

    def states(self) -> list[Any]:
        return [
            (r["id"], r["kind"], r["input"].get("key"), r["state"].get("status"))
            for r in self.rows()
        ]

    def script(self) -> dict[str, Any]:
        found = [r for r in self.rows() if r["input"].get("kind") == "model"]
        return found[0] if found else {"id": 0, "state": {"status": "none"}}

    def child(self, key: str) -> dict[str, Any]:
        return waited(
            lambda: next((r for r in self.rows() if r["input"].get("key") == key), None)
        )

    def until(self, key: str, status: str) -> int:
        waited(lambda: self.child(key)["state"]["status"] == status, status)
        return self.child(key)["id"]

    def parked(self, *keys: str) -> dict[str, Any]:
        """The script's call once it waits for exactly these nested calls."""

        def found() -> Any:
            row = self.script()
            on = row["state"].get("on")
            ids = [self.child(key)["id"] for key in keys]
            quiet = not self.host.scheduler.wake()["active"]
            return on == ids and quiet and row

        row = waited(found, f"not parked on {keys}: {self.script()['state']}")
        assert row["state"]["policy"] == "any" and _status(row) == "waiting"
        return row

    def answer(self, key: str, value: Any = YES) -> str:
        assert self.host.scheduler is not None
        return self.host.scheduler.signal(self.child(key)["id"], APPROVAL, "go", value)

    def result(self) -> Any:
        def ended() -> bool:
            assert self.session.failure is None
            return self.script()["state"]["status"] == "terminal"

        try:
            waited(ended)
        except AssertionError:
            pytest.fail(f"the script did not end: {self.states()} {self.errors}")
        waited(lambda: not self.host.scheduler.wake()["active"])
        return codemode_result(self.session, self.cid)

    def output(self) -> str:
        found = self.result()
        assert not found.is_error, found.content.value
        return str(found.content.value.split("Output:\n\n", 1)[-1])


@pytest.fixture(name="rig", params=["memory", "sqlite"])
def rig_fixture(tmp_path, monkeypatch, request, observed):
    isolated(monkeypatch, tmp_path)
    storage = (
        MemoryStorage()
        if request.param == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
    )
    rig = Rig(tmp_path, storage)
    yield rig
    rig.gate.opened.set()
    rig.held.set()
    rig.session.close(timeout=10)


@pytest.fixture(name="stored")
def stored_fixture(tmp_path, monkeypatch, observed):
    isolated(monkeypatch, tmp_path)
    path = str(tmp_path / "session.sqlite")
    rig = Rig(tmp_path, open_sqlite_storage(path, mode="create"))
    yield rig
    rig.gate.opened.set()
    rig.session.close(timeout=10)


BOTH = """\
order = []
calls = {n: tools.gated.submit({"v": n}) for n in "ab"}
for n in "ab":
    order.append(calls[n].result())
text("|".join(order))
"""


def workers(observed: Observed) -> int:
    """How many attempts ran a worker."""
    return observed.kinds().count("fingerprint")


def test_it_stops_without_an_outcome_and_an_answer_replays_it(rig, observed):
    rig.start('b = tools.echo({"v": "p"})\ntext(b + "|" + tools.gated({"v": "a"}))')
    row = rig.parked("c2")
    assert row["state"].get("until") is None
    assert observed.of("result") == [] and workers(observed) == 1
    assert [e["id"] for e in observed.of("journal")[-1]["entries"]] == [1]
    assert runs(rig.root) == ['"p"'] and rig.passes == ["c1/c2"]
    rig.host.offset += MINUTE
    assert rig.answer("c2") == "delivered"
    assert rig.output() == "echo p|echo a"
    assert workers(observed) == 2
    assert runs(rig.root) == ['"p"', '"a"'] and rig.passes == ["c1/c2"] * 2
    # The parked call's row has its whole span, over the park.
    first, second = rig.result().details["calls"]
    assert (first["name"], first["status"]) == ("echo", "ok")
    assert (second["name"], second["status"]) == ("gated", "ok")
    assert second["durationMs"] >= MINUTE > first["durationMs"]


def test_a_script_that_never_waits_on_parked_calls_only_does_not_park(rig, observed):
    rig.start(
        "n = 0\nfor i in range(5): n += len(tools.echo({'v': i}))\n"
        "rest = [tools.echo.submit({'v': i}) for i in range(5)]\n"
        "text(n + len([r.result() for r in rest]))"
    )
    assert rig.output() == "35"
    assert workers(observed) == 1 and observed.of("park") == []


def test_a_script_that_leaves_a_parked_call_behind_ends_it(rig, observed):
    """Its clean-up runs, as for any tool that leaves a sleeping call."""
    rig.start(
        "a = tools.gated.submit({'v': 'a'})\nb = tools.parker.submit({'v': 'b'})\n"
        "hold()\ntext('left')"
    )
    # Not a third tool call: those run one at a time, in any order.
    rig.until("c1", "sleeping")
    rig.until("c2", "sleeping")
    rig.held.set()
    assert rig.output() == "left"
    for key in ("c1", "c2"):
        assert rig.child(key)["state"]["outcome"]["status"] == "aborted"
    assert rig.parker.cancels == [{"job": 7}] and rig.passes == ["c1/c1"]
    assert runs(rig.root) == [] and workers(observed) == 1


def test_a_running_call_keeps_it_until_only_parked_ones_are_left(rig, observed):
    rig.start(
        "calls = [tools.gated.submit({'v': 'a'})]\nhold()\n"
        "calls += [tools.gate.submit({'v': 's'}), tools.echo.submit({'v': 'f'})]\n"
        "text([c.result() for c in calls])"
    )
    rig.until("c1", "sleeping")
    rig.held.set()
    waited(lambda: rig.gate.started)
    time.sleep(0.2)
    assert rig.script()["state"]["status"] == "running" and observed.of("park") == []
    rig.gate.opened.set()
    rig.parked("c1")
    rig.answer("c1")
    assert rig.output() == '["echo a", "gate \\"s\\"", "echo f"]'
    assert workers(observed) == 2


def test_a_global_keeps_it_running_and_runs_once(rig, observed):
    rig.start("a = tools.gated.submit({'v': 'a'})\ntext(hold() + a.result())")
    rig.until("c1", "sleeping")
    time.sleep(0.2)
    assert rig.script()["state"]["status"] == "running"
    rig.held.set()
    rig.parked("c1")
    rig.answer("c1")
    assert rig.output() == "heldecho a"


def test_each_answer_wakes_it_and_it_parks_on_the_rest(rig, observed):
    rig.start(BOTH)
    rig.parked("c1", "c2")
    rig.answer("c2")
    rig.parked("c1")
    assert [e["id"] for e in observed.of("journal")[-1]["entries"]] == [2]
    rig.answer("c1", NO)
    result = rig.result()
    assert result.is_error and "Not approved" in result.content.value
    assert runs(rig.root) == ['"b"'] and workers(observed) == 3


def test_calls_that_ended_while_no_script_ran_come_in_the_order_they_ended(
    stored, observed
):
    stored.start(BOTH)
    stored.parked("c1", "c2")
    stored.answer("c2")
    stored.answer("c1")
    assert stored.output() == "echo a|echo b"


def test_a_deadline_ends_a_parked_script(rig, observed, monkeypatch):
    from pipy_harness.native.durable import codemode_journal

    monkeypatch.setattr(
        codemode_journal,
        "_now",
        lambda: int(time.time() * 1000 + rig.host.offset),
    )
    rig.start(
        '// @options: {"timeout_ms": 60000}\n'
        'tools.echo({"v": "p"})\ntools.gated({"v": "a"})\ntext("never")'
    )
    row = rig.parked("c2")
    deadline = observed.of("start")[0]["deadline"]
    assert row["state"]["until"] == deadline
    assert rig.host.scheduler.wake() == {"active": False, "at": deadline}
    rig.host.offset += MINUTE
    rig.host.scheduler.resume()
    result = rig.result()
    assert result.is_error and "deadline passed" in result.content.value
    calls = result.details["calls"]
    assert [(c["name"], c["status"]) for c in calls] == [
        ("echo", "ok"),
        ("gated", "cancelled"),
    ]
    # No result says how long the open call took (Pi).
    assert ["durationMs" in call for call in calls] == [True, False]
    assert workers(observed) == 1 and runs(rig.root) == ['"p"']
    assert rig.child("c2")["state"]["outcome"]["status"] == "aborted"


def test_parking_again_never_moves_the_deadline(rig, observed):
    rig.start('// @options: {"timeout_ms": 60000}\n' + BOTH)
    first = rig.parked("c1", "c2")["state"]["until"]
    rig.answer("c1")
    assert rig.parked("c2")["state"]["until"] == first
    rig.answer("c2")
    assert rig.output() == "echo a|echo b"


def test_an_abort_ends_a_parked_script_and_its_calls(rig, observed):
    rig.start("tools.parker({'v': 'a'})\ntext('never')")
    rig.parked("c1")
    asyncio.run(rig.host.scheduler.aabort_conversation(rig.cid))
    waited(lambda: rig.script()["state"]["status"] == "terminal")
    assert rig.script()["state"]["outcome"]["status"] == "aborted"
    assert rig.parker.cancels == [{"job": 7}] and workers(observed) == 1


def test_a_parked_script_goes_on_in_the_next_process(stored, observed):
    """Closed while parked, twice: no restart is counted, nothing runs again."""
    stored.start("b = tools.echo({'v': 'p'})\n" + BOTH + "text(b)")
    stored.parked("c2", "c3")
    stored.reopen()
    stored.parked("c2", "c3")
    assert workers(observed) == 1 and "restarts" not in stored.script()
    stored.answer("c3")
    stored.parked("c2")
    stored.reopen()
    stored.answer("c2")
    output = stored.output()
    assert "echo a|echo b\n" in output and output.endswith("echo p")
    assert sorted(runs(stored.root)) == ['"a"', '"b"', '"p"']


def test_a_registry_change_asks_the_gates_again_without_a_worker(rig, observed):
    rig.start("text(tools.gated({'v': 'a'}))")
    rig.parked("c1")
    rig.host.registry.install(tool_hooks("other", beforeTool=lambda *_: None))
    waited(lambda: len(rig.passes) > 1)
    rig.parked("c1")
    assert workers(observed) == 1
    rig.answer("c1")
    assert json.dumps(rig.output()) == '"echo a"'
