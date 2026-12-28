"""B32: a ``beforeTool`` hook holds a call for an answer (Pi 1.6).

Pi 1.12.0 (145f6b3a) ``harness-tool-gates.test.ts``: the call sleeps in its
``call`` phase, every wake asks all hooks again, and an open or a change of
the registry wakes it before its time.
"""

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from generation_support import admit, agent_of
from report_routes import report_routes_reset, route  # noqa: F401 - autouse
from test_round_lane import concurrent_rig
from test_tool_boundaries import isolated
from test_tool_hooks import harness, hooked, model, results, tool_hooks
from test_tool_nested import PLANS, nested_definitions, tool_results
from tool_support import counts

from pipy_harness.native.durable.live_tools import _status
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.signals import define_signal
from pipy_harness.native.durable.sqlite import open_sqlite_storage

DAY = 24 * 60 * 60 * 1000
APPROVAL = define_signal(
    "test.approval",
    1,
    {
        "type": "object",
        "properties": {"allow": {"type": "boolean"}},
        "required": ["allow"],
    },
)
YES, NO = {"allow": True}, {"allow": False}
LATE = "No approval within a day"


def waited(check, what=""):
    end = time.monotonic() + 15
    while not (found := check()):
        assert time.monotonic() < end, what
        time.sleep(0.01)
    return found


def approvals(passes, name="approvals", only=lambda _call: True):
    """Pi's approval gate: asks for the call, with a deadline fixed at its
    first pass."""

    async def before(call, api, _context):
        if not only(call):
            return None
        passes.append(call.id)
        state = await api.read_signal(APPROVAL, "go")
        until = await api.memo("approvals.until", api.now() + DAY)
        if state is None:
            return {"sleep": {"signals": [APPROVAL.key("go")], "until": until}}
        if state.kind == "expired":
            return {"block": LATE}
        return None if state.value["allow"] else {"block": "Not approved"}

    return tool_hooks(name, beforeTool=before)


class Chat:
    """One prompt whose answer calls ``keyed``, over a session it may reopen."""

    def __init__(self, root, storage):
        self.root, self.offset = root, 0.0
        self.session = Session(storage, on_report=route)
        self.task = self.conversation = None

    def start(self, *extensions, definitions=None):
        generation, tool, snapshot = definitions or hooked(self.root, *extensions)
        if self.task is None:
            self.conversation, _, self.task = admit(self.session, generation, snapshot)
        pair = [generation, tool]
        self.registry = getattr(agent_of(pair), "registry", None)
        self.scheduler = TaskScheduler(
            self.session,
            pair,
            agent=agent_of(pair),
            now=lambda: time.time() * 1000 + self.offset,
        )
        self.scheduler.open()
        self.scheduler.resume()
        return self

    def rows(self):
        return [r.to_tree() for r in self.scheduler.inspect()]

    def sleeping(self):
        return [
            row
            for row in self.rows()
            if row["kind"] == "pi.tool" and row["state"]["status"] == "sleeping"
        ]

    def gated(self, *, nested=False):
        """The tool call that sleeps at its gates; the caller of a nested
        call keeps running."""

        def find():
            idle = nested or not self.scheduler.wake()["active"]
            return idle and self.sleeping()

        return waited(find, "no call sleeps")[0]

    def signal(self, id, value, key="go"):
        return self.scheduler.signal(id, APPROVAL, key, value)

    def done(self):
        def ended():
            assert self.session.failure is None
            row = next(r for r in self.rows() if r["id"] == self.task)
            return row["state"]["status"] == "terminal" and row

        return waited(ended, "the run did not end")["state"]["outcome"]["status"]

    def text(self):
        (entry,) = results(self.session, self.conversation)
        return model(entry).content.value

    def ran(self):
        return counts(self.root)["calls"]


@pytest.fixture(name="chat", params=["memory", "sqlite"])
def chat_fixture(tmp_path, monkeypatch, request):
    isolated(monkeypatch, tmp_path)
    chat = Chat(
        tmp_path,
        MemoryStorage()
        if request.param == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create"),
    )
    yield chat
    chat.session.close(timeout=10)


@pytest.fixture(name="stored")
def stored_fixture(tmp_path, monkeypatch):
    """A SQLite chat, and ``reopen`` for the next process."""
    isolated(monkeypatch, tmp_path)
    path = str(tmp_path / "session.sqlite")
    chat = Chat(tmp_path, open_sqlite_storage(path, mode="create"))

    def reopen(*extensions):
        chat.session.close(timeout=10)
        chat.session = Session(open_sqlite_storage(path, mode="open"), on_report=route)
        return chat.start(*extensions)

    chat.reopen = reopen
    yield chat
    chat.session.close(timeout=10)


def test_a_call_waits_before_it_runs_and_runs_once_approved(chat):
    passes = []
    row = chat.start(approvals(passes)).gated()
    assert row["state"]["checkpoint"]["phase"] == "call"
    assert row["state"]["signals"] == [APPROVAL.key("go")]
    assert _status(row) == "sleeping"
    assert chat.ran() == 0
    assert chat.signal(row["id"], YES) == "delivered"
    assert chat.done() == "completed"
    assert (len(passes), chat.ran()) == (2, 1)
    assert chat.text() == "actual fixture output"


def test_a_denial_blocks_the_call(chat):
    row = chat.start(approvals([])).gated()
    chat.signal(row["id"], NO)
    assert chat.done() == "completed" and chat.ran() == 0
    assert chat.text() == harness("blocked", "Tool call blocked: Not approved")


def test_the_deadline_blocks_the_call_and_closes_a_late_answer(chat):
    row = chat.start(approvals([])).gated()
    chat.offset = DAY
    chat.scheduler.resume()
    assert chat.done() == "completed" and chat.ran() == 0
    assert chat.text() == harness("blocked", f"Tool call blocked: {LATE}")
    assert chat.signal(row["id"], YES) == "closed"


def test_every_wake_asks_all_gates_in_order_and_the_first_sleep_stops_them(chat):
    passes, quiet = [], []
    later = tool_hooks("quiet", beforeTool=lambda call, *_: quiet.append(call.id))
    row = chat.start(approvals(passes), later).gated()
    assert (len(passes), len(quiet)) == (1, 0)
    chat.signal(row["id"], YES)
    chat.done()
    assert (len(passes), len(quiet), chat.ran()) == (2, 1, 1)


@pytest.mark.parametrize(
    "sleep",
    [
        {},
        {"signals": []},
        {"until": "soon"},
        {"until": 1.0, "why": "typo"},
        {"signals": [{"signal": "test.approval"}]},
    ],
)
def test_a_sleep_that_cannot_end_or_is_malformed_ends_the_call(chat, sleep):
    chat.start(tool_hooks(beforeTool=lambda *_: {"sleep": sleep}))
    assert chat.done() == "completed" and chat.ran() == 0
    assert "[error (invalid_park)] Tool call cannot wait at its gates: " in chat.text()


def test_a_used_key_cannot_hold_the_call_again(chat):
    chat.start(
        tool_hooks(beforeTool=lambda *_: {"sleep": {"signals": [APPROVAL.key("go")]}})
    )
    chat.signal(chat.gated()["id"], YES)
    assert chat.done() == "completed" and chat.ran() == 0
    assert "[error (invalid_park)]" in chat.text()


def test_a_registry_change_asks_the_gates_installed_then(chat):
    passes = []
    chat.start(approvals(passes)).gated()
    chat.registry.install(Extension("other"))
    waited(lambda: len(passes) == 2)
    chat.gated()
    chat.registry.uninstall("approvals")
    assert chat.done() == "completed"
    assert (len(passes), chat.ran()) == (2, 1)


def test_a_change_while_the_gate_runs_wakes_its_sleep(chat):
    passes, entered, release = [], threading.Event(), threading.Event()

    def before(*_):
        passes.append(None)
        count = len(passes)
        if count == 1:
            entered.set()
            assert release.wait(10)
        if count < 3:
            return {"sleep": {"signals": [APPROVAL.key(f"k{count}")]}}
        return None

    chat.start(tool_hooks("slow", beforeTool=before))
    assert entered.wait(10)
    chat.registry.install(Extension("other"))
    release.set()
    waited(lambda: len(passes) == 2)
    assert chat.signal(chat.gated()["id"], YES, "k2") == "delivered"
    assert chat.done() == "completed" and len(passes) == 3


def test_an_open_asks_again_so_a_removed_gate_lets_the_call_run(stored):
    passes = []
    stored.start(approvals(passes)).gated()
    stored.reopen()
    assert stored.done() == "completed"
    assert (len(passes), stored.ran()) == (1, 1)


def test_an_open_keeps_waiting_while_the_gate_still_holds(stored):
    passes = []
    first = stored.start(approvals(passes)).gated()
    stored.reopen(approvals(passes))
    waited(lambda: len(passes) == 2)
    row = stored.gated()
    # The first pass fixed the deadline; the open did not move it.
    assert row["state"]["until"] == first["state"]["until"]
    stored.signal(row["id"], YES)
    assert stored.done() == "completed" and stored.ran() == 1


def test_an_open_after_the_deadline_expires_the_key(stored):
    row = stored.start(approvals([])).gated()
    stored.offset = 2 * DAY
    stored.reopen(approvals([]))
    assert stored.done() == "completed" and stored.ran() == 0
    assert stored.text() == harness("blocked", f"Tool call blocked: {LATE}")
    assert stored.signal(row["id"], YES) == "closed"


def test_an_abort_ends_a_held_call(chat):
    row = chat.start(approvals([])).gated()
    asyncio.run(chat.scheduler.aabort_conversation(chat.conversation))
    assert chat.done() == "aborted" and chat.ran() == 0
    assert chat.signal(row["id"], YES) == "closed"


def nested(call):
    return "/" in call.id


@pytest.mark.parametrize("how", ["signal", "deadline", "change"])
def test_a_nested_call_is_held_while_its_caller_waits(chat, how):
    passes = []
    hooks = approvals(passes, only=nested).hooks[0].handlers.items()
    definitions = nested_definitions(chat.root, "one", hooks=hooks)
    row = chat.start(definitions=definitions).gated(nested=True)
    assert (len(passes), chat.ran()) == (1, 0)
    if how == "signal":
        chat.signal(row["id"], YES)
    elif how == "deadline":
        chat.offset = DAY
        chat.scheduler.resume()
    else:
        chat.registry.uninstall("audit")
    assert chat.done() == "completed"
    assert chat.ran() == (0 if how == "deadline" else 1)
    (result,) = tool_results(chat.session, chat.conversation)
    assert (LATE in result.content.value) == (how == "deadline")


def test_held_leaf_calls_run_beside_each_other_once_approved(chat, monkeypatch):
    """Codemode's paid calls (DE38b5) overlap also after a gate held them."""

    def leaves(nested_tools):
        with ThreadPoolExecutor() as pool:
            calls = [
                pool.submit(nested_tools.execute, "keyed", {"x": x}, leaf=True)
                for x in (2, 3)
            ]
            return [call.result() for call in calls]

    monkeypatch.setitem(PLANS, "leaves", leaves)
    both = threading.Barrier(2, timeout=10)
    hooks = approvals([], only=nested).hooks[0].handlers.items()
    chat.start(
        definitions=nested_definitions(
            chat.root,
            "leaves",
            hooks=hooks,
            barrier=lambda _cut: both.wait(),
            cut="invoke-before-effect",
        )
    )
    held = waited(lambda: len(rows := chat.sleeping()) == 2 and rows)
    for row in held:
        chat.signal(row["id"], YES)
    assert chat.done() == "completed"
    (result,) = tool_results(chat.session, chat.conversation)
    assert result.content.value.count(":False:") == 2


def test_a_nested_call_that_cannot_wait_returns_the_error_to_its_caller(chat):
    def before(call, *_):
        return {"sleep": {}} if nested(call) else None

    chat.start(
        definitions=nested_definitions(
            chat.root, "one", hooks={"beforeTool": before}.items()
        )
    )
    assert chat.done() == "completed" and chat.ran() == 0
    (result,) = tool_results(chat.session, chat.conversation)
    assert "[error (invalid_park)]" in result.content.value


@pytest.mark.parametrize("beside", [True, False])
def test_the_other_calls_of_a_parallel_round_run_while_one_is_held(chat, beside):
    """The answer comes while a sibling runs (``beside``) or after all ended."""
    entered, release = threading.Event(), threading.Event()

    def hold(call):
        if call == "call:0":
            release.set()  # the held call ran beside its sibling
        elif beside and call == "call:2":
            entered.set()
            assert release.wait(10)

    rig, state = concurrent_rig(chat.root, ("read", "bash", "edit"), hold)
    rig.registry.install(approvals([], only=lambda call: call.name == "read"))
    chat.conversation, chat.task = rig.admit(chat.session)
    chat.start(definitions=(rig.generation, rig.tool, None))
    if beside:
        assert entered.wait(10)
    row = chat.gated(nested=beside)
    if not beside:
        assert sorted(state["ended"]) == ["call:1", "call:2"]
    chat.signal(row["id"], YES)
    assert chat.done() == "completed"
    assert sorted(state["ended"]) == ["call:0", "call:1", "call:2"]
