"""DE34e, phase ``tool-search-v1``: Pi's ``tool-search.test.ts`` scenarios,
native against the pinned capture.

``scripts/durable_reference/cases/tool-search.mts`` runs the six scenarios of
Pi durable 1.12.0's ``tool-search.test.ts`` and the tool's thrown errors and
limits over the faux provider on MemoryStorage and Node SQLite (reopened);
its output is ``tests/fixtures/durable/tool-search-v1.expected.json``
(``scripts/durable_tool_search_comparison.py`` reruns it in the pinned
runtime). This file runs the same steps through the native durable
``tool_search`` over Memory and SQLite, the SQLite transcript read again
after a reopen, and compares every observation: each request's offered tool
names, the ``tool_search`` declaration the model receives (decision 13: byte
for byte), the offered, deferred and callable tools and ``modelTools`` at
each step, every tool result (text, ``isError``, ``details``), the
``pi.system`` tool changes and the ``pi.tool`` task endings. Pi's Harness
reports are checked on the capture alone (none were made).

Declared differences (decision 11), masked by :func:`declared` and counted,
so a declaration that no longer applies fails: Pi's Harness renders a thrown
error as ``[error] <message>`` and ends the tool task ``failed``; native
renders the diagnostic code (``[error (tool_error)] <message>``) and ends it
``completed``.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from test_durable_tool_search import (
    DONE,
    FRESH,
    Host,
    Script,
    call,
    entries,
    issue_tool,
    model_tools,
    registry,
)
from test_tool_boundaries import isolated

from pipy_harness.native.durable.agent import AgentChange, ListEdit
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.generation_tasks import TOOL_NAME
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import TaskQuery

FIXTURE = Path(__file__).parents[1] / "fixtures/durable/tool-search-v1.expected.json"
EXPECTED: dict[str, Any] = json.loads(FIXTURE.read_text())
SCENARIOS = [
    "offers-after-load",
    "load-order",
    "loads-by-name",
    "extension-gone",
    "branches-and-reset",
    "no-match",
    "errors",
]


class Recorded(Script):
    """The native faux wire, also recording the ``tool_search`` declaration
    the model receives (once, as the Pi case does)."""

    def __init__(self, root, responses, trace):
        super().__init__(root, responses)
        self.trace = trace

    def post_json(self, url, **kwargs):
        for tool in kwargs["body"].get("tools", []):
            function = tool["function"]
            if self.trace["declaration"] is None and function["name"] == "tool_search":
                self.trace["declaration"] = {
                    "name": function["name"],
                    "description": function["description"],
                    "parameters": function["parameters"],
                }
        return super().post_json(url, **kwargs)


class Run:
    """One scenario on one backend: the host, its conversation and the trace
    the Pi case writes."""

    def __init__(self, open_session, root: Path, responses, *, grow=False):
        self.open_session, self.root = open_session, root
        self.trace: dict[str, Any] = {
            "requests": [],
            "declaration": None,
            "steps": [],
            "results": [],
            "system": [],
            "toolTasks": [],
        }
        self.session = open_session("create")
        self.host = Host(self.session, root, responses, registry(root, grow=grow))
        self.host.generation = replace_wire(
            self.host, Recorded(root, responses, self.trace)
        )
        self.cid = self.host.create()

    def step(self, label: str) -> None:
        self.trace["steps"].append(
            [
                label,
                {
                    "offered": self.host.offered(self.cid),
                    "deferred": self.host.deferred(self.cid),
                    "callable": self.host.callable(self.cid),
                    "modelTools": model_tools(self.session, self.cid),
                },
            ]
        )

    def offered(self, cid: int, label: str) -> None:
        self.trace["steps"].append([label, {"offered": self.host.offered(cid)}])

    def conversation(self):
        found = self.host.conversations.conversation(self.cid)
        assert found is not None
        return found

    def finish(self) -> dict[str, Any]:
        live = transcript(self.session, self.cid)
        self.session.close(timeout=10)
        reopened = self.open_session("open")
        if reopened is not None:
            try:
                assert transcript(reopened, self.cid) == live
            finally:
                reopened.close(timeout=10)
        from test_durable_tool_search import requests

        self.trace["requests"] = requests(self.root)
        self.trace.update(live)
        return self.trace


def replace_wire(host: Host, wire: Script):
    """The host's generation definition over ``wire``."""
    from generation_support import definition
    from test_durable_tool_search import NO_RETRY

    return definition(host.root, wire, agent=host.source, retry=NO_RETRY)


def transcript(session, cid: int) -> dict[str, Any]:
    """Pi's transcript facts: tool results, ``pi.system`` tool changes and
    ``pi.tool`` task endings."""

    rows = entries(session, cid)
    results = []
    for row in rows:
        if row["kind"] != "pi.tool-result":
            continue
        message: Any = decode_canonical(row["model"][0])
        details = message.details
        results.append(
            {
                "text": message.content.value,
                "isError": message.is_error,
                "details": details if isinstance(details, dict) else None,
            }
        )
    system = []
    for row in rows:
        if row["kind"] != "pi.system":
            continue
        change: Any = decode_canonical(row["model"][0])
        system.append(
            {
                "added": [d.name for d in change.tools_added] or None,
                "removed": list(change.tools_removed) or None,
            }
        )
    tasks = session.commit(
        lambda tx: tx.scan_tasks(
            TaskQuery({"kind": TOOL_NAME, "conversationId": cid}), 100
        )
    ).items
    endings = []
    for task in sorted(tasks, key=lambda each: each.id):
        state = task.to_tree()["state"]
        endings.append(state["outcome"]["status"] if "outcome" in state else state)
    return {"results": results, "system": system, "toolTasks": endings}


# -- the scenarios, step for step as the Pi case -------------------------------------


def offers_after_load(open_session, root):
    run = Run(
        open_session,
        root,
        [
            call("tool_search", {"query": "github issue", "limit": 1}),
            call("github_get_issue", {"number": 42}, "c2"),
            DONE,
        ],
    )
    run.step("before")
    run.host.submit(run.cid)
    run.step("after")
    return run.finish()


def load_order(open_session, root):
    run = Run(
        open_session,
        root,
        [
            call("tool_search", {"query": "repositories", "limit": 1}),
            call("tool_search", {"query": "issue", "limit": 1}, "c2"),
            DONE,
        ],
    )
    run.host.submit(run.cid)
    run.step("after")
    return run.finish()


def loads_by_name(open_session, root):
    run = Run(
        open_session,
        root,
        [call("grow"), DONE, call("grow", call_id="c2"), DONE],
        grow=True,
    )
    run.host.submit(run.cid)
    run.step("grown")
    run.conversation().configure(
        AgentChange(
            model_tools=ListEdit(remove=["github_get_issue"], add=["github_get_issue"])
        )
    )
    run.step("removed")
    run.host.submit(run.cid, "again")
    run.step("lifted")
    return run.finish()


def extension_gone(open_session, root):
    run = Run(
        open_session,
        root,
        [
            call("tool_search", {"query": "github issue", "limit": 1}),
            DONE,
            call("tool_search", {"query": "repositories", "limit": 1}, "c2"),
            DONE,
        ],
    )
    run.host.submit(run.cid)
    run.host.registry.install(Extension("tool:github_get_issue"))
    run.step("gone")
    run.host.registry.install(
        Extension("tool:github_get_issue", tools=(issue_tool(root),))
    )
    run.step("back")
    run.conversation().configure(AgentChange(model_tools=["alpha", "tool_search"]))
    run.step("explicit")
    run.host.submit(run.cid, "more")
    run.step("appended")
    return run.finish()


def branches_and_reset(open_session, root):
    run = Run(
        open_session,
        root,
        [call("tool_search", {"query": "github issue", "limit": 1}), DONE],
    )
    run.host.submit(run.cid)
    rows = entries(run.session, run.cid)
    conversation = run.conversation()
    before = conversation.fork(rows[0]["id"], {"kind": "ownerless"})
    after = conversation.fork(rows[-1]["id"], {"kind": "ownerless"})
    run.offered(before.id, "fork-before")
    run.offered(after.id, "fork-after")
    conversation.reset()
    run.host.submit(run.cid, FRESH)
    run.step("reset")
    return run.finish()


def no_match(open_session, root):
    run = Run(
        open_session, root, [call("tool_search", {"query": "weather forecast"}), DONE]
    )
    run.host.submit(run.cid)
    run.step("after")
    return run.finish()


def errors(open_session, root):
    run = Run(
        open_session,
        root,
        [
            call("tool_search", {"query": ""}),
            call("tool_search", {"query": " \t"}, "c2"),
            call("tool_search", {"query": "issue", "limit": 0}, "c3"),
            call("tool_search", {"query": "issue", "limit": -2}, "c4"),
            call("tool_search", {"query": "issue", "limit": 1.5}, "c5"),
            # JSON 2.0 on the native wire: the integer 2, as Pi's number 2.
            call(
                "tool_search", {"query": "github", "limit": 2.0, "verbose": True}, "c6"
            ),
            DONE,
        ],
    )
    run.host.submit(run.cid)
    run.step("after")
    return run.finish()


RUNS: dict[str, Callable[..., dict[str, Any]]] = {
    "offers-after-load": offers_after_load,
    "load-order": load_order,
    "loads-by-name": loads_by_name,
    "extension-gone": extension_gone,
    "branches-and-reset": branches_and_reset,
    "no-match": no_match,
    "errors": errors,
}

# -- declared differences --------------------------------------------------------------

NATIVE_ERROR = "<harness>\n[error (tool_error)] "
PI_ERROR = "<harness>\n[error] "
# Scenario -> (error texts rewritten, task endings rewritten): every declared
# difference must still occur.
DECLARED = {"errors": (5, 5)}


def declared(
    name: str, trace: dict[str, Any]
) -> tuple[dict[str, Any], tuple[int, int]]:
    """Native's trace with the declared differences of decision 11 written
    as Pi's: a thrown error's text and its task's ending."""

    value = copy.deepcopy(trace)
    texts = endings = 0
    errored = []
    for index, result in enumerate(value["results"]):
        if result["isError"] and result["text"].startswith(NATIVE_ERROR):
            result["text"] = PI_ERROR + result["text"][len(NATIVE_ERROR) :]
            texts += 1
            errored.append(index)
    # One pi.tool task per tool result, in call order.
    for index in errored:
        if value["toolTasks"][index] == "completed":
            value["toolTasks"][index] = "failed"
            endings += 1
    return value, (texts, endings)


# -- the comparison ------------------------------------------------------------------


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request):
    return request.param


def opener(backend: str, root: Path):
    memory = MemoryStorage()

    def open_session(mode: str):
        if backend == "memory":
            # A Memory store does not outlive its process: nothing to reopen.
            return Session(memory) if mode == "create" else None
        return Session(open_sqlite_storage(str(root / "session.sqlite"), mode=mode))

    return open_session


def test_the_capture_covers_pis_six_cases_and_the_errors():
    """The fixture holds every scenario, Memory and SQLite agreed (the Pi
    case refuses otherwise), and no report was made."""
    assert list(EXPECTED) == SCENARIOS
    for name, trace in EXPECTED.items():
        assert trace["reports"] == [], name
        assert trace["declaration"]["name"] == "tool_search", name


def pi(name: str) -> dict[str, Any]:
    """The capture of a scenario without Pi's reports (checked on their
    own: native has no Harness report sink to compare)."""
    return copy.deepcopy(
        {key: value for key, value in EXPECTED[name].items() if key != "reports"}
    )


@pytest.mark.parametrize("name", SCENARIOS)
def test_native_gives_pis_trace(backend, tmp_path, monkeypatch, name):
    isolated(monkeypatch, tmp_path)
    actual = RUNS[name](opener(backend, tmp_path), tmp_path)
    masked, counts = declared(name, actual)
    assert counts == DECLARED.get(name, (0, 0))
    assert masked == pi(name)


def test_the_declaration_is_pis_byte_for_byte(tmp_path, monkeypatch):
    """Decision 13: the foreign schema keeps Pi's declaration, so the model
    receives the same name, description and parameters JSON."""
    isolated(monkeypatch, tmp_path)
    actual = no_match(opener("memory", tmp_path), tmp_path)
    expected = EXPECTED["no-match"]["declaration"]
    assert json.dumps(actual["declaration"], ensure_ascii=False) == json.dumps(
        expected, ensure_ascii=False
    )


def test_a_changed_capture_fails(tmp_path, monkeypatch):
    """Negative controls: an edited capture or an undeclared difference
    fails the comparison."""
    isolated(monkeypatch, tmp_path)
    actual = errors(opener("memory", tmp_path), tmp_path)
    masked, _ = declared("errors", actual)
    assert masked == pi("errors")
    # Without the mask the declared differences show.
    assert actual != pi("errors")
    edited = pi("errors")
    edited["steps"][0][1]["modelTools"] = {"add": ["github_get_issue"]}
    assert masked != edited
    edited = pi("errors")
    edited["requests"][-1] = edited["requests"][-1][:-1]
    assert masked != edited
    # The edits were made on copies: the shared capture is unchanged.
    assert masked == pi("errors")
