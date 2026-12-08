"""DE33d: durable ``write`` and ``edit`` calls on the environment.

Pi durable 1.5.0 (pin ``f9a26365``) ``write.ts`` and ``edit.ts`` as durable
tool calls: the model's calls run through the conversation's environment
(``Conversations(env=...)``), settle with Pi's text and ``EditToolDetails``
over Memory and SQLite, and are projected again after a reopen. Both tools
are ``unsafe`` (Pi's default): a Session close while a write holds its
queue slot, and a SIGKILL of the host after the call's intent committed
(before the write) or after the write (before the receipt), settle the call
``interrupted`` without a second write; the file holds the whole old or the
whole new content, and the queue, which is process-local, is empty again.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
from generation_support import Wire, admit, definition, seed
from test_env_call import (
    backend_fixture,  # noqa: F401 - fixture
    drain,
    last_kind,
    results,
    store_fixture,  # noqa: F401 - fixture
    tool_rows,
)
from test_tool_boundaries import isolated

from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.durable.agent import AgentChange, configure
from pipy_harness.native.durable.coding_tools.file_tools import (
    create_edit_tool,
    create_write_tool,
)
from pipy_harness.native.durable.coding_tools.mutation_queue import pending_keys
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    define_tool_task,
)
from pipy_harness.native.http import JsonResponse

ORIGINAL = "﻿alpha\r\nbeta\r\ngamma\r\n"
EDITED = "﻿ALPHA\r\nbeta\r\nGAMMA\r\n"
WRITE = ("write", {"path": "a.txt", "content": ORIGINAL})
# A model's shapes: ``edits`` as a JSON string plus a top-level pair.
EDIT = (
    "edit",
    {
        "path": "a.txt",
        "edits": json.dumps([{"oldText": "alpha", "newText": "ALPHA"}]),
        "oldText": "gamma",
        "newText": "GAMMA",
    },
)
DETAILS = {
    "diff": "-1 alpha\n+1 ALPHA\n 2 beta\n-3 gamma\n+3 GAMMA",
    "patch": (
        "--- a.txt\n+++ a.txt\n@@ -1,3 +1,3 @@\n-alpha\n+ALPHA\n beta\n-gamma\n+GAMMA\n"
    ),
    "firstChangedLine": 1,
}
DUPLICATE = (
    "edit",
    {"path": "a.txt", "edits": [{"oldText": "A", "newText": "b"}]},
)


def harness_error(message):
    return f"<harness>\n[error (tool_error)] {message}\n</harness>"


class ArgWire(Wire):
    """A provider whose round ``n`` calls the tools of ``rounds[n]`` with
    their arguments."""

    def __init__(self, rounds):
        super().__init__()
        self.rounds = rounds

    def post_json(self, url, **kwargs):
        calls = self.rounds[len(self.calls)]
        self.calls.append((url, kwargs))
        message: dict = {"content": "done"}
        if calls:
            message["tool_calls"] = [
                {
                    "id": f"call:{len(self.calls)}:{i}",
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments)},
                }
                for i, (name, arguments) in enumerate(calls)
            ]
        return JsonResponse(
            200,
            {
                "choices": [
                    {
                        "message": message,
                        "finish_reason": "tool_calls" if calls else "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 1,
                    "completion_tokens": 1,
                    "total_tokens": 2,
                },
            },
        )


class Rig:
    """A generation offering the durable ``write`` and ``edit`` (both
    ``unsafe``), a tool task running them, and the work directory ``work``
    as the conversation's ``cwd``."""

    def __init__(self, root: Path, rounds):
        self.root = root
        self.work = root / "work"
        self.work.mkdir(exist_ok=True)
        write, edit = create_write_tool(), create_edit_tool()
        registry: Registry[DurableTool] = Registry()
        registry.install(
            Extension(
                "coding-tools",
                tools=(DurableTool(write.definition), DurableTool(edit.definition)),
            )
        )
        self.source = AgentSource(registry)
        self.wire = ArgWire(rounds)
        self.generation = definition(root, self.wire, agent=self.source)
        self.tool = define_tool_task(
            {
                "write": ToolRegistration(write, "pi.coding.write", "1", "unsafe"),
                "edit": ToolRegistration(edit, "pi.coding.edit", "1", "unsafe"),
            },
            workspace_root=root,
        )
        self.seed = snapshot_provider_request(
            replace(
                seed(root).request,
                system_prompt="",
                available_tools=(write.definition, edit.definition),
            )
        )

    def admit(self, session):
        conversation, _, task = admit(session, self.generation, self.seed)
        change = AgentChange(cwd=str(self.work), model_tools=["write", "edit"])
        session.commit(lambda tx: configure(tx, conversation, change))
        return conversation, task

    def run(self, session):
        return drain(session, [self.generation, self.tool], self.source)


def local(target):
    return LocalExecutionEnv(cwd=target.cwd or "/")


def texts(session, conversation):
    return [(r.is_error, r.content.value) for r in results(session, conversation)]


def test_write_and_edit_settle_through_the_environment(store, tmp_path):
    """A write creates the file (BOM and CRLF as sent), an edit whose
    arguments ``prepare_arguments`` repairs changes it with Pi's text and
    details, a duplicate match is an error result; the file keeps its BOM
    and line endings, and a reopen projects the same results."""
    session = store.session
    Conversations(session, env=local)
    rig = Rig(tmp_path, ((WRITE,), (EDIT,), (DUPLICATE,), ()))
    conversation, _ = rig.admit(session)
    rig.run(session)
    duplicate = (
        "Found 4 occurrences of the text in a.txt. The text must be unique. "
        "Please provide more context to make it unique."
    )
    assert texts(session, conversation) == [
        (False, "Successfully wrote to a.txt"),
        (False, "Successfully replaced 2 block(s) in a.txt."),
        (True, harness_error(duplicate)),
    ]
    assert [r.details for r in results(session, conversation)][1] == DETAILS
    assert (rig.work / "a.txt").read_bytes() == EDITED.encode()
    assert last_kind(session, conversation) == "pi.assistant"
    assert pending_keys() == ()
    before = results(session, conversation)
    session = store.reopen()
    assert results(session, conversation) == before


def test_without_an_environment_both_tools_answer_an_error_result(store, tmp_path):
    session = store.session
    rig = Rig(tmp_path, ((WRITE, EDIT), ()))
    conversation, _ = rig.admit(session)
    rig.run(session)
    message = harness_error("No execution environment is configured")
    assert texts(session, conversation) == [(True, message), (True, message)]
    assert not (rig.work / "a.txt").exists()


class HeldWrite(LocalExecutionEnv):
    """Holds the write of ``held`` until the call's cancel event is set, then
    writes it anyway (a write that was already under way settles); counts
    every write in ``writes.log`` next to its ``cwd``."""

    entered = threading.Event()

    def write_file(self, path, content, *, cancel=None):
        with open(Path(self.cwd).parent / "writes.log", "a") as log:
            log.write(f"{content!r}\n")
        if content == "held":
            HeldWrite.entered.set()
            assert cancel is not None and cancel.wait(20)
            return super().write_file(path, content)
        return super().write_file(path, content, cancel=cancel)


def writes(root: Path) -> list[str]:
    path = root / "writes.log"
    return path.read_text().splitlines() if path.exists() else []


def wait_until(check, seconds: float = 15) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.02)
    return check()


def test_a_session_close_while_a_write_holds_its_slot(store, tmp_path):
    """The close cancels the call while its write holds the queue slot; the
    write settles (whole new content) and releases the slot. After a reopen
    the unsafe call ends interrupted without a second write, and the next
    round's write of the same file runs at once: the queue is empty."""
    HeldWrite.entered = threading.Event()
    session = store.session
    held = lambda target: HeldWrite(cwd=target.cwd)  # noqa: E731
    Conversations(session, env=held)
    rig = Rig(
        tmp_path,
        (
            (("write", {"path": "a.txt", "content": "held"}),),
            (("write", {"path": "a.txt", "content": "after"}),),
            (),
        ),
    )
    (rig.work / "a.txt").write_text("before")
    conversation, _ = rig.admit(session)
    scheduler = TaskScheduler(session, [rig.generation, rig.tool], agent=rig.source)
    scheduler.open()
    scheduler.resume()
    assert HeldWrite.entered.wait(15)
    assert len(pending_keys()) == 1
    session = store.reopen()
    assert wait_until(lambda: pending_keys() == ())
    assert (rig.work / "a.txt").read_text() == "held"
    Conversations(session, env=held)
    rig.run(session)
    (first, second) = results(session, conversation)
    assert first.is_error and "interrupted" in first.content.value
    assert (second.is_error, second.content.value) == (
        False,
        "Successfully wrote to a.txt",
    )
    assert writes(tmp_path) == ["'held'", "'after'"]
    assert (rig.work / "a.txt").read_text() == "after"
    assert last_kind(session, conversation) == "pi.assistant"


PROGRAM = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from test_coding_tools_write_edit_receipt import Rig, CUT_ROUNDS
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

path, point = Path(sys.argv[1]), sys.argv[3]


def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # Stay here until the kernel delivers the signal.
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")


class Cut(LocalExecutionEnv):
    # The call's intent is committed before the tool runs: ``before`` dies
    # in the write before it writes, ``after`` once the write returned,
    # before the receipt.
    def write_file(self, file, content, *, cancel=None):
        with open(Path(self.cwd).parent / "writes.log", "a") as log:
            log.write(f"{content!r}\n")
        if point == "before":
            die()
        result = super().write_file(file, content, cancel=cancel)
        die()
        return result


session = Session(open_sqlite_storage(str(path), mode="create"))
Conversations(session, env=lambda target: Cut(cwd=target.cwd))
rig = Rig(path.parent, CUT_ROUNDS[sys.argv[4]])
(rig.work / "a.txt").write_bytes(sys.argv[5].encode())
conversation, _ = rig.admit(session)
scheduler = TaskScheduler(session, [rig.generation, rig.tool], agent=rig.source)
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
raise AssertionError("the cut was not reached")
"""

OLD = "old\r\nkept\r\n"
CUT_ROUNDS = {
    "write": ((("write", {"path": "a.txt", "content": "new\n"}),), ()),
    "edit": (
        (("edit", {"path": "a.txt", "edits": [{"oldText": "old", "newText": "new"}]}),),
        (),
    ),
}
NEW = {"write": "new\n", "edit": "new\r\nkept\r\n"}


def read_cut(path):
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        (row,) = tool_rows(session)
        return row["id"], row["state"]["status"], row["conversationId"]
    finally:
        session.close(timeout=10)


@pytest.mark.parametrize("point", ["before", "after"])
@pytest.mark.parametrize("tool", ["write", "edit"])
def test_a_sigkill_around_the_write_settles_interrupted_without_a_second_write(
    tmp_path, monkeypatch, tool, point
):
    """A SIGKILL after the call's intent committed and before the write, or
    after the write and before the receipt. Two reopens read the same
    running call; resumed in a new process (an empty queue) it settles
    interrupted without a second write, and the file holds the whole old or
    the whole new content."""
    isolated(monkeypatch, tmp_path)
    path = tmp_path / "session.sqlite"
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            PROGRAM,
            str(path),
            os.path.dirname(__file__),
            point,
            tool,
            OLD,
        ],
        timeout=60,
        env={**os.environ},
        check=False,
    )
    assert child.returncode == -signal.SIGKILL, child
    file = tmp_path / "work" / "a.txt"
    expected = OLD if point == "before" else NEW[tool]
    assert file.read_bytes() == expected.encode()
    first = read_cut(path)
    assert read_cut(path) == first
    _task, status, conversation = first
    assert status == "running"
    assert len(writes(tmp_path)) == 1
    session = Session(open_sqlite_storage(str(path), mode="open"))
    try:
        Conversations(session, env=local)
        rig = Rig(tmp_path, ((),))
        rig.run(session)
        (row,) = tool_rows(session)
        assert row["state"]["status"] == "terminal"
        (settled,) = results(session, conversation)
        assert settled.is_error and "interrupted" in settled.content.value
        assert last_kind(session, conversation) == "pi.assistant"
        assert pending_keys() == ()
    finally:
        session.close(timeout=10)
    assert len(writes(tmp_path)) == 1
    assert file.read_bytes() == expected.encode()
