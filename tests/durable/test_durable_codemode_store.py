"""DE37a: the durable codemode store (``pi.codemode.store``).

Pi durable 1.5.0 (pin ``f9a26365``) ``src/codemode/codemode.ts``
(``CodemodeStoreDoc``, the store read into ``Start.store`` in
``execute``'s first commit, ``complete``) and the store cases of
``test/codemode.test.ts`` and ``test/codemode-checkpoints.test.ts``: the
store is a rewindable, as-of document of the conversation; the first commit
of a call copies its values into ``start.store``; a successful script's
writes are stored with its result as pending and applied, deletes then
sets, in the commit that saves the call's receipt (DE37 decision 3), so an
abort, a restart limit or a failed receipt before it leaves the store
unchanged. Values are the JSON text ``store()`` wrote (decision 4).
Memory and SQLite (reopened between steps); SQLite SIGKILL cuts with the
hook blocking after the kill. See ``docs/specs/2026-12-08-durable-de37-slices.md``.
"""

from __future__ import annotations

import asyncio
import os
import re
import signal
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from pathlib import Path
from typing import Any, cast

import pytest
from test_durable_codemode_replay import Attempts, Rig, edit, entries_after
from test_durable_codemode_tool import (
    NoWorker,
    Observed,
    codemode_registry,
    needs_runtime,
    runs,
)
from test_durable_tool_search import DONE, Host, call, entries, tool_results
from test_tool_boundaries import isolated

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.loop_policy import AgentToolResultTransform
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.codemode.prelude import ScriptStore
from pipy_harness.native.durable import codemode_journal, codemode_tool
from pipy_harness.native.durable.canonical_codec import encode_canonical
from pipy_harness.native.durable.codemode_docs import STORE_DOC, apply_store_writes
from pipy_harness.native.durable.codemode_tool import (
    CODEMODE_EXTENSION,
    CODEMODE_TOOL_NAME,
    IMPLEMENTATION,
    REVISION,
)
from pipy_harness.native.durable.generation import message_entry
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.durable.tool_parks import ToolPark
from pipy_harness.native.durable.tool_resolution import executable_tool
from pipy_harness.native.tools.base import ToolArgumentError

TESTS_DIR = Path(__file__).parent
OWNERLESS = {"kind": "ownerless"}

# Reads ``k`` and stores the next count: what each call saw is its output.
STEP = 'n = load("k")\ntext(repr(n))\nstore("k", (n or 0) + 1)\n'
# Writes, deletes and a nested call.
WRITES = (
    'store("gone")\nstore("k", [1, "two"])\nstore("n", 2**60 + 1)\n'
    'text(tools.echo({"v": 1}))\n'
)


# A value the scripts above delete, there before each call (review round 1).
SEED = {"gone": '"old"'}
SEEDED = ({"values": SEED}, 0)
WRITTEN = {"k": '[1,"two"]', "n": "1152921504606846977"}


def seed(session: Session, cid: int) -> None:
    def write(tx: Any) -> None:
        tx.doc(STORE_DOC, conversation_id=cid)["values"].update(SEED)

    session.commit(write)


def turns(codes: list[str]) -> list[Any]:
    """Responses for one codemode call per turn (Pi's faux provider answers
    by the number of assistant messages)."""
    responses: list[Any] = []
    for number, code in enumerate(codes, 1):
        responses += [call(CODEMODE_TOOL_NAME, {"code": code}, f"c{number}"), DONE]
    return responses


def redact(call: Any, result: Any, api: Any, context: Any) -> Any:
    if call.name != CODEMODE_TOOL_NAME:
        return None
    return ProductContent("redacted " + str(len(result.content.value)))


def to_error(call: Any, result: Any, api: Any, context: Any) -> Any:
    if call.name != CODEMODE_TOOL_NAME:
        return None
    return AgentToolResultTransform(ProductContent("hook error"), is_error=True)


def to_success(call: Any, result: Any, api: Any, context: Any) -> Any:
    if call.name != CODEMODE_TOOL_NAME:
        return None
    return AgentToolResultTransform(ProductContent("hook success"), is_error=False)


HOOKS = {"redact": redact, "to_error": to_error, "to_success": to_success}


def store_registry(root: Path, hook: str | None = None) -> Registry[Any]:
    value = codemode_registry(root)
    if hook is not None:
        value.install(
            Extension("audit", hooks=(Hook("pi.tool", {"afterTool": HOOKS[hook]}),))
        )
    return value


def store_host(
    session: Session, root: Path, codes: list[str], hook: str | None = None
) -> Host:
    return Host(session, root, turns(codes), store_registry(root, hook))


def store_values(session: Session, cid: int) -> dict[str, str] | None:
    found = session.snapshot(STORE_DOC, conversation_id=cid)
    return None if found is None else cast(dict[str, Any], found.value.thaw())["values"]


def store_shape(session: Session, cid: int) -> Any:
    """The store's value and how many deltas it took since its base."""
    found = session.snapshot(STORE_DOC, conversation_id=cid)
    return None if found is None else (found.value.thaw(), found.deltas_since_base)


def codemode_results(session: Session, cid: int) -> list[Any]:
    return [r for r in tool_results(entries(session, cid)) if r.tool_name == "codemode"]


def timeless(result: Any) -> str:
    """A result's text with the layout's wall time (real time) masked."""
    return re.sub(r"Wall time [0-9.]+ seconds", "Wall time", result.content.value)


def printed(result: Any) -> str:
    """The last line of a script's output."""
    assert not result.is_error, result.content.value
    return str(result.content.value).rstrip("\n").rsplit("\n", 1)[-1]


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request: pytest.FixtureRequest) -> str:
    return str(request.param)


class Steps:
    """One session on the test's backend; SQLite reopens between steps."""

    def __init__(self, backend: str, root: Path) -> None:
        self.backend, self.root = backend, root
        self.path = root / "session.sqlite"
        self.session = self._open("create")
        self._host: Host | None = None

    def _open(self, mode: str) -> Session:
        if self.backend == "memory":
            return Session(MemoryStorage())
        return Session(open_sqlite_storage(str(self.path), mode=mode))

    def host(self, codes: list[str], hook: str | None = None) -> Host:
        """The session's host (one per session)."""
        if self._host is None:
            self._host = store_host(self.session, self.root, codes, hook)
        return self._host

    def reopen(self) -> None:
        if self.backend == "sqlite":
            self.session.close(timeout=10)
            self.session = self._open("open")
            self._host = None


@pytest.fixture(name="steps")
def steps_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backend: str):
    isolated(monkeypatch, tmp_path)
    steps = Steps(backend, tmp_path)
    yield steps
    steps.session.close(timeout=10)


# -- per conversation, as of a fork ----------------------------------------------------


@needs_runtime
def test_store_values_are_kept_per_conversation_as_of_a_fork(steps):
    """Pi "keeps store() values per conversation, as of a fork's entry": a
    later call loads what an earlier one stored; a fork at the first input
    sees the store as of that entry, and neither side sees the other's
    later writes."""
    codes = [STEP] * 3
    host = steps.host(codes)
    cid = host.create()
    host.submit(cid)
    first_input = entries(steps.session, cid)[0]["id"]
    assert [printed(r) for r in codemode_results(steps.session, cid)] == ["None"]
    assert store_values(steps.session, cid) == {"k": "1"}
    steps.reopen()
    steps.host(codes).submit(cid)
    assert printed(codemode_results(steps.session, cid)[-1]) == "1"
    assert store_values(steps.session, cid) == {"k": "2"}
    steps.reopen()
    child = steps.session.commit(
        lambda tx: tx.fork_conversation(cid, first_input, OWNERLESS)
    ).id
    assert store_values(steps.session, child) is None
    host = steps.host(codes)
    host.submit(child)
    assert [printed(r) for r in codemode_results(steps.session, child)] == ["None"]
    assert store_values(steps.session, child) == {"k": "1"}
    assert store_values(steps.session, cid) == {"k": "2"}
    steps.reopen()
    steps.host(codes).submit(cid)
    steps.reopen()
    steps.host(codes).submit(child)
    assert [printed(r) for r in codemode_results(steps.session, cid)] == [
        "None",
        "1",
        "2",
    ]
    assert [printed(r) for r in codemode_results(steps.session, child)] == [
        "None",
        "1",
    ]
    assert store_values(steps.session, cid) == {"k": "3"}
    assert store_values(steps.session, child) == {"k": "2"}
    # Historical reads: the store as of the first input and of the first
    # call's result.
    rows = entries(steps.session, cid)
    first_result = next(row["id"] for row in rows if row["kind"] == "pi.tool-result")
    early = steps.session.snapshot_as_of(STORE_DOC, conversation_id=cid, at=first_input)
    assert early is None
    later = steps.session.snapshot_as_of(
        STORE_DOC, conversation_id=cid, at=first_result
    )
    assert later.value.thaw() == {"values": {"k": "1"}}


# -- checkpoints -----------------------------------------------------------------------


def test_the_store_checkpoints_after_64_deltas_keeping_history_and_forks(
    tmp_path, monkeypatch, backend
):
    """Pi "checkpoints the codemode store after 64 deltas without changing
    historical reads or forks"."""
    isolated(monkeypatch, tmp_path)
    steps = Steps(backend, tmp_path)
    try:
        cid = steps.session.commit(lambda tx: tx.create_conversation(OWNERLESS)).id
        at: list[int] = []
        counts: list[int] = []

        def write(tx: Any, number: int) -> int:
            tx.doc(STORE_DOC, conversation_id=cid)["values"]["k"] = str(number)
            return int(tx.append_entry(cid, {"kind": "note"}).id)

        for number in range(1, 70):
            at.append(steps.session.commit(lambda tx, n=number: write(tx, n)))
            counts.append(
                steps.session.snapshot(STORE_DOC, conversation_id=cid).deltas_since_base
            )
            if number == 32:
                fork = steps.session.commit(
                    lambda tx: tx.fork_conversation(cid, at[31], OWNERLESS)
                ).id
        # 64 deltas after the first write's base, then a checkpoint.
        assert counts[:65] == list(range(65))
        assert counts[65] == 0
        steps.reopen()
        as_of = steps.session.snapshot_as_of(STORE_DOC, conversation_id=cid, at=at[31])
        assert as_of.value.thaw() == {"values": {"k": "32"}}
        assert store_values(steps.session, fork) == {"k": "32"}
        late = steps.session.commit(
            lambda tx: tx.fork_conversation(cid, at[31], OWNERLESS)
        ).id
        assert store_values(steps.session, late) == {"k": "32"}
        assert store_values(steps.session, cid) == {"k": "69"}
    finally:
        steps.session.close(timeout=10)


# -- exact values ----------------------------------------------------------------------

EXACT = [
    'store("x", 1)\nstore("big", 2**60 + 1)\nd = {1: "a", "1": "b"}\n'
    'store("d", d)\ntext(repr(load("d")))\n',
    "text(f\"{load('x')!r} {load('big')!r} {load('d')!r}\")\nstore(\"x\", 1.0)\n",
    'text(repr(load("x")))\nstore("x", 0.0)\n',
    'text(repr(load("x")))\nstore("x", -0.0)\n',
    'text(repr(load("x")))\n',
]


@needs_runtime
def test_values_keep_their_json_text(steps):
    """Decision 4: ``1``, ``1.0``, ``0.0``, ``-0.0`` and ``2**60 + 1`` load
    as written; a dict with keys ``1`` and ``"1"`` is the normalized text,
    and a later load equals the same run's own."""
    cid = None
    printed_lines = []
    for number in range(len(EXACT)):
        host = steps.host(EXACT)
        if cid is None:
            cid = host.create()
        host.submit(cid)
        printed_lines.append(printed(codemode_results(steps.session, cid)[-1]))
        steps.reopen()
    assert printed_lines == [
        "{'1': 'b'}",
        "1 1152921504606846977 {'1': 'b'}",
        "1.0",
        "0.0",
        "-0.0",
    ]
    assert store_values(steps.session, cid) == {
        "x": "-0.0",
        "big": "1152921504606846977",
        "d": '{"1":"b"}',
    }


SURROGATES = """\
refused = []
for key, value in [
    ("\\ud800", 1),
    ("\\ud83d\\ude00", 1),
    ("k", "\\ud800"),
    ("k", ["\\ud83d\\ude00"]),
]:
    try:
        store(key, value)
    except ValueError as error:
        refused.append(str(error))
store("\\U0001F600", 1)
text(f"{len(refused)} {refused[0]}")
"""


@needs_runtime
def test_store_refuses_surrogate_code_points_before_anything_is_recorded(steps):
    host = steps.host([SURROGATES])
    cid = host.create()
    host.submit(cid)
    assert printed(codemode_results(steps.session, cid)[0]) == (
        "4 store() keys and values cannot hold surrogate code points"
    )
    assert store_values(steps.session, cid) == {"\U0001f600": "1"}


def test_the_prelude_store_refuses_surrogates_also_for_the_ordinary_tool():
    """The prelude is shared: the ordinary tool's ``store()`` refuses them
    too, deletions included, and records nothing."""
    pair = chr(0xD83D) + chr(0xDE00)
    store = ScriptStore({"a": "1"})
    for key, value in (
        (chr(0xD800), 1),
        (pair, 1),
        ("k", "x" + chr(0xDFFF)),
        ("k", {pair: 1}),
        (chr(0xDC00), None),
    ):
        with pytest.raises(ValueError, match="cannot hold surrogate code points"):
            store.store(key, value)
    assert store.writes() == []


class Lenient(str):
    """A ``str`` whose own ``encode`` lets surrogates through."""

    def encode(self, encoding: str = "utf-8", errors: str = "strict") -> bytes:
        return str.encode(self, encoding, "surrogatepass")


def test_a_str_subclass_cannot_answer_for_its_surrogates():
    """Review round 1: the check encodes the underlying string."""
    store = ScriptStore({})
    with pytest.raises(ValueError, match="cannot hold surrogate code points"):
        store.store(Lenient("a" + chr(0xD800)), 1)
    assert store.writes() == []
    store.store("\U0001f600", "\U0001f600")
    assert store.writes() == [["\U0001f600", '"\U0001f600"']]


# -- pinned on start, separate from the ordinary store ---------------------------------

PINNED = 'a = load("k")\ntools.echo({"v": 1})\ntext(f"{a!r} {load(\'k\')!r}")\n'


@needs_runtime
def test_the_start_pins_the_store_for_every_rerun(rig, tmp_path, monkeypatch):
    """A value written by another call between a call's start and its rerun
    is not seen by the rerun's ``load()``."""

    def between(api: Any) -> None:
        async def change(tx: Any) -> None:
            (await tx.doc(STORE_DOC))["values"]["k"] = '"later"'

        api.commit(change)

    port = Attempts(tmp_path, entries_after(1), between)
    result = rig.run(PINNED, port)
    assert printed(result) == "None None"
    assert store_values(rig.session, conversation_of(rig.session)) == {"k": '"later"'}


def conversation_of(session: Session) -> int:
    from test_durable_codemode_tool import codemode_task

    return int(codemode_task(session)["conversationId"])


@needs_runtime
def test_the_durable_tool_writes_no_custom_entry(steps):
    host = steps.host([WRITES])
    cid = host.create()
    seed(steps.session, cid)
    host.submit(cid)
    kinds = {row["kind"] for row in entries(steps.session, cid)}
    assert not any("custom" in kind for kind in kinds), kinds
    assert store_values(steps.session, cid) == WRITTEN


# -- the writes land with the receipt ---------------------------------------------------


@needs_runtime
def test_a_failed_script_changes_no_value(steps):
    host = steps.host(['store("gone")\nstore("k", 1)\nraise RuntimeError("no")\n'])
    cid = host.create()
    seed(steps.session, cid)
    host.submit(cid)
    (result,) = codemode_results(steps.session, cid)
    assert result.is_error
    assert store_values(steps.session, cid) == SEED


@needs_runtime
def test_writes_apply_when_after_tool_rewrites_the_success_to_an_error(steps):
    host = steps.host([WRITES], hook="to_error")
    cid = host.create()
    seed(steps.session, cid)
    host.submit(cid)
    (result,) = codemode_results(steps.session, cid)
    assert result.is_error and result.content.value == "hook error"
    assert store_values(steps.session, cid) == WRITTEN


def raising_after(monkeypatch: pytest.MonkeyPatch, error: Exception) -> list[str]:
    """The codemode port stores its result, then raises ``error``."""
    real = codemode_tool.DurableCodemodeTool.invoke
    stored: list[str] = []

    def invoke(self: Any, request: Any, context: Any) -> Any:
        result = real(self, request, context)
        assert not isinstance(result, ToolPark)
        stored.append(result.output_text)
        raise error

    monkeypatch.setattr(codemode_tool.DurableCodemodeTool, "invoke", invoke)
    return stored


@needs_runtime
@pytest.mark.parametrize("hook", [None, "to_success"])
def test_a_port_that_fails_after_its_result_applies_no_write(steps, monkeypatch, hook):
    """A fault after ``_complete`` (the port raises): the receipt is a
    failure, the store is unchanged, also when ``afterTool`` rewrites it to
    a success."""
    stored = raising_after(monkeypatch, RuntimeError("after the result"))
    host = steps.host([WRITES], hook=hook)
    cid = host.create()
    seed(steps.session, cid)
    host.submit(cid)
    assert stored and "echo 1" in stored[0]
    (result,) = codemode_results(steps.session, cid)
    assert hook is not None or result.is_error
    assert store_values(steps.session, cid) == SEED


@needs_runtime
def test_a_port_argument_error_rewritten_to_a_success_applies_no_write(
    steps, monkeypatch
):
    raising_after(
        monkeypatch, ToolArgumentError(CODEMODE_TOOL_NAME, "refused after the result")
    )
    host = steps.host([WRITES], hook="to_success")
    cid = host.create()
    seed(steps.session, cid)
    host.submit(cid)
    (result,) = codemode_results(steps.session, cid)
    assert not result.is_error and result.content.value == "hook success"
    assert store_values(steps.session, cid) == SEED


@needs_runtime
def test_an_abort_between_the_result_and_the_receipt_changes_no_value(
    steps, monkeypatch
):
    """A conversation abort that lands after the result's commit, before
    the receipt: the call settles interrupted and the store is unchanged."""
    real = codemode_tool.DurableCodemodeTool.invoke
    holder: dict[str, Any] = {}

    def invoke(self: Any, request: Any, context: Any) -> Any:
        result = real(self, request, context)
        scheduler: TaskScheduler = holder["host"].scheduler
        aborting = threading.Thread(
            target=lambda: asyncio.run(scheduler.aabort_conversation(holder["cid"])),
            daemon=True,
        )
        aborting.start()
        holder["aborting"] = aborting
        # The tool returns its result only once the abort reached it.
        assert context.cancel_event.wait(30)
        return result

    monkeypatch.setattr(codemode_tool.DurableCodemodeTool, "invoke", invoke)
    host = steps.host([WRITES])
    holder["host"] = host
    cid = holder["cid"] = host.create()
    seed(steps.session, cid)
    task = steps.session.commit(lambda tx: start_generation(tx, host, cid))
    scheduler = host.open()
    record = asyncio.run(asyncio.wait_for(scheduler.await_task(task), 60))
    holder["aborting"].join(30)
    assert record.to_tree()["state"]["outcome"]["status"] == "aborted"
    from test_durable_codemode_tool import codemode_task

    state = codemode_task(steps.session)["state"]
    assert state["status"] == "terminal"
    # Its abort settles its own ``aborted`` result (Pi's abort handler,
    # DE45c-R4); the outcome keeps that it may have run.
    outcome = state["outcome"]
    assert (outcome["status"], outcome["reason"]) == ("aborted", "interrupted")
    assert outcome["result"]["kind"] == "model"
    assert store_values(steps.session, cid) == SEED
    assert runs(steps.root) == ["1"]


def start_generation(tx: Any, host: Host, cid: int) -> int:
    tx.append_entry(cid, message_entry(AgentUserMessage(ProductContent("go"))))
    return int(
        tx.create_task(
            host.generation,
            encode_canonical(host.seed),
            ownership={"kind": "conversation"},
            conversation_id=cid,
        )
    )


# -- refusals and divergence change no value --------------------------------------------


@pytest.fixture(name="rig")
def rig_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backend: str):
    """DE36's in-process rerun harness, its codemode registration with the
    store's receipt hook."""
    import test_durable_codemode_replay as replay

    isolated(monkeypatch, tmp_path)
    rig = Rig(backend, tmp_path, monkeypatch)
    real_registry = replay.registry_of

    def registry_of(root: Path, port: Attempts) -> Any:
        value = real_registry(root, port)
        registration = ToolRegistration(
            port,
            IMPLEMENTATION,
            REVISION,
            "safe",
            on_receipt=apply_store_writes,
        )
        value.install(
            Extension(
                CODEMODE_EXTENSION,
                tools=(executable_tool(registration, callers=("model",)),),
            )
        )
        return value

    monkeypatch.setattr(replay, "registry_of", registry_of)
    yield rig
    for session in rig.sessions:
        session.close(timeout=10)


TWO_CALLS = 'store("k", 1)\ntools.echo({"v": 1})\ntools.echo({"v": 2})\ntext("done")\n'


def refusal(kind: str) -> Any:
    def change(run: dict[str, Any], journal: dict[str, Any]) -> None:
        if kind == "diverged":
            journal["entries"][0]["issuedAfter"] = 5
        elif kind == "fingerprint":
            run["start"]["fingerprint"] = "another sandbox"
        elif kind == "version":
            run["start"]["version"] = 0
        else:
            run["start"]["deadline"] = run["start"]["startedAt"]

    return edit(change)


@needs_runtime
@pytest.mark.parametrize("kind", ["diverged", "fingerprint", "version", "deadline"])
def test_a_decided_outcome_changes_no_value(rig, tmp_path, kind):
    port = Attempts(tmp_path, entries_after(1), refusal(kind))
    result = rig.run(TWO_CALLS, port)
    assert result.is_error, result.content.value
    (stored,) = port.of("rerun", "result")
    assert stored["isError"] is True
    assert store_values(rig.session, conversation_of(rig.session)) is None


@needs_runtime
def test_a_rerun_that_completes_applies_its_writes_once(rig, tmp_path):
    port = Attempts(tmp_path, entries_after(1))
    result = rig.run(TWO_CALLS, port)
    assert not result.is_error, result.content.value
    assert store_values(rig.session, conversation_of(rig.session)) == {"k": "1"}
    assert runs(tmp_path) == ["1", "2"]


# -- process death ------------------------------------------------------------------------

CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]).parent))
root, cut, code, hook = Path(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5] or None
from test_durable_codemode_store import seed, store_host
from pipy_harness.native.durable import codemode_journal, codemode_tool, tool_execution
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # Stay here until the kernel delivers the signal.
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")

point = cut.removeprefix("de36-")

def observe(event, value):
    if point == "result" and event == "result":
        die()
    if point == "start" and event == "start":
        die()
    if point == "admission" and event == "fingerprint":
        die()

codemode_journal._observe = observe
if cut.startswith("de36-"):
    # A start as DE36 pinned it: an empty store, whatever the conversation has.
    real_start_of = codemode_journal._start_of
    def start_of(*args):
        return real_start_of(*args[:-1], {})
    codemode_journal._start_of = start_of
if cut == "complete":
    async def complete(self, outcome):
        die()
    codemode_journal.CodemodeCall._complete = complete
if cut == "in-receipt":
    real_apply = codemode_tool.apply_store_writes
    async def apply(tx, completed):
        await real_apply(tx, completed)
        die()
    codemode_tool.apply_store_writes = apply
if cut == "after-receipt":
    real_receive = tool_execution._Tool.receive
    async def receive(self, *args, **kwargs):
        await real_receive(self, *args, **kwargs)
        die()
    tool_execution._Tool.receive = receive
session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
host = store_host(session, root, [code], hook)
cid = host.create()
seed(session, cid)
host.submit(cid)
raise AssertionError("the cut was not reached")
"""

KILLED = 'store("gone")\nstore("k", [1, "two"])\ntext("stored")\n'
UPGRADED = 'text(repr(load("gone")))\nstore("k", 1)\n'


def run_child(tmp_path: Path, cut: str, code: str, hook: str | None = None) -> None:
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            CHILD,
            str(TESTS_DIR),
            str(tmp_path),
            cut,
            code,
            hook or "",
        ],
        timeout=120,
        env={**os.environ},
        capture_output=True,
        text=True,
        check=False,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr[-4000:]
    with closing(sqlite3.connect(tmp_path / "session.sqlite")) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


class Limited(Host):
    """A host whose scheduler allows ``limit`` restarts."""

    limit = 5

    def open(self) -> TaskScheduler:
        if self.scheduler is None:
            self.scheduler = TaskScheduler(
                self.session,
                [self.generation, self.tool],
                agent=self.source,
                restart_limit=self.limit,
            )
            self.conversations.attach(self.scheduler)
            self.scheduler.open()
            self.scheduler.resume()
        return self.scheduler


def resume(
    root: Path, code: str, hook: str | None = None, limit: int = 5
) -> tuple[Any, Any, Any]:
    """Reopen the killed session and let its generation end: the codemode
    result, the store and the store before the generation went on."""
    session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="open"))
    try:
        cid = conversation_of(session)
        before = store_shape(session, cid)
        host = Limited(session, root, turns([code]), store_registry(root, hook))
        host.limit = limit
        scheduler = host.open()
        generation = next(
            r for r in scheduler.inspect() if r.to_tree()["kind"] == "pi.generation"
        )
        asyncio.run(asyncio.wait_for(scheduler.await_task(generation.id), 60))
        results = codemode_results(session, cid)
        return (results[0] if results else None), store_shape(session, cid), before
    finally:
        session.close(timeout=10)


def uninterrupted(root: Path, code: str, hook: str | None = None) -> tuple[Any, Any]:
    root.mkdir()
    session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
    try:
        host = store_host(session, root, [code], hook)
        cid = host.create()
        seed(session, cid)
        host.submit(cid)
        (result,) = codemode_results(session, cid)
        return result, store_shape(session, cid)
    finally:
        session.close(timeout=10)


@needs_runtime
@pytest.mark.parametrize("hook", [None, "redact"])
def test_a_sigkill_before_the_receipt_applies_the_writes_once(
    tmp_path, monkeypatch, hook
):
    """Killed after the result's commit, before the receipt: the store is
    unchanged; the rerun returns the stored result without a worker, runs
    ``afterTool`` as on any completion, and the receipt applies the writes
    once, as without the kill."""
    isolated(monkeypatch, tmp_path)
    expected, expected_store = uninterrupted(tmp_path / "plain", KILLED, hook)
    run_child(tmp_path, "result", KILLED, hook)
    monkeypatch.setattr(codemode_journal, "start_script", NoWorker())
    result, after, before = resume(tmp_path, KILLED, hook)
    assert before == SEEDED
    assert timeless(result) == timeless(expected)
    assert result.is_error is expected.is_error is False
    assert after == expected_store
    assert after[0] == {"values": {"k": '[1,"two"]'}}


@needs_runtime
def test_a_sigkill_before_the_receipt_at_the_restart_limit_changes_no_value(
    tmp_path, monkeypatch
):
    isolated(monkeypatch, tmp_path)
    run_child(tmp_path, "result", KILLED)
    monkeypatch.setattr(codemode_journal, "start_script", NoWorker())
    result, after, before = resume(tmp_path, KILLED, limit=1)
    assert before == after == SEEDED
    assert result.is_error
    assert result.content.value == (
        "<harness>\nTool execution was interrupted once; it is not run again.\n</harness>"
    )


@needs_runtime
@pytest.mark.parametrize("cut", ["in-receipt", "after-receipt", "complete"])
def test_a_sigkill_around_the_receipt_applies_the_writes_once(
    tmp_path, monkeypatch, cut
):
    """``in-receipt``: killed inside the receipt's commit, which rolls
    back: neither receipt nor writes; the reopen returns the stored result
    and its receipt applies them once. ``after-receipt``: the receipt
    committed and its acknowledgement was lost: it wins on reopen and the
    writes are not applied again. ``complete``: killed after the script
    ended, before its result's commit: the rerun replays and the writes land
    once."""
    isolated(monkeypatch, tmp_path)
    expected, expected_store = uninterrupted(tmp_path / "plain", KILLED)
    run_child(tmp_path, cut, KILLED)
    if cut != "complete":
        monkeypatch.setattr(codemode_journal, "start_script", NoWorker())
    result, after, before = resume(tmp_path, KILLED)
    assert before == (expected_store if cut == "after-receipt" else SEEDED)
    assert timeless(result) == timeless(expected)
    assert after == expected_store


@needs_runtime
@pytest.mark.parametrize("recorded", [True, False])
def test_a_start_from_before_the_store_reruns_by_its_fingerprint(
    tmp_path, monkeypatch, recorded
):
    """Decision 5: a start whose fingerprint was recorded under another
    sandbox (DE36's prelude) is refused once, nothing runs and no value
    changes; one without a recorded fingerprint records the new one and
    replays with its empty store, whatever the conversation's store holds."""
    isolated(monkeypatch, tmp_path)
    run_child(tmp_path, "de36-admission" if recorded else "de36-start", UPGRADED)
    observed = Observed()
    monkeypatch.setattr(codemode_journal, "_observe", observed)
    if recorded:
        real_start = codemode_journal.start_script

        def start_script(*args: Any, on_started: Any = None, **kwargs: Any) -> Any:
            return real_start(
                *args,
                on_started=lambda fingerprint: on_started(fingerprint + " (DE37a)"),
                **kwargs,
            )

        monkeypatch.setattr(codemode_journal, "start_script", start_script)
    result, after, before = resume(tmp_path, UPGRADED)
    assert before == SEEDED
    assert len(observed.of("result")) == 1
    if recorded:
        assert result.is_error
        assert "the sandbox changed since it started" in result.content.value
        assert after == SEEDED
    else:
        assert not result.is_error, result.content.value
        assert observed.of("fingerprint")
        assert printed(result) == "None"
        assert after[0] == {"values": {**SEED, "k": "1"}}
