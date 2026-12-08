"""DE33b: a durable edit's result and details round-trip through the receipt.

Pi durable 1.5.0 (pin ``f9a26365``) ``edit.ts`` answers a successful edit
with one text block and ``EditToolDetails`` (``diff``, ``patch``,
``firstChangedLine``); a failed one throws, which its Harness stores as an
error result without output and with a ``tool_error`` diagnostic. Here a
registry tool built on the DE33b edit core (reading and writing a file
directly; the environment is DE33d's) repairs its arguments with
``prepare_edit_arguments``, settles over Memory and SQLite, is projected
again after a reopen, and survives a SIGKILL right after its result commits
without running again.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from test_tool_adapters import (
    completed,
    drain,
    ext,
    run,
    session_fixture,  # noqa: F401 - the Memory and SQLite session fixture
    setup,
    tool_results,
)
from test_tool_boundaries import isolated

from pipy_harness.native.agent.content import TextContent
from pipy_harness.native.durable.coding_tools.edit import (
    INVALID_EDITS,
    edit_content,
    edit_error_result,
    edit_result,
    prepare_edit_arguments,
    validate_edit_input,
)
from pipy_harness.native.durable.coding_tools.edit_diff import Edit, EditError
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.tools.base import ToolDefinition

ORIGINAL = "﻿alpha\r\nbeta\r\ngamma\r\n"
# A model's shapes: ``edits`` as a JSON string plus a top-level pair.
SENT = {
    "path": "a.txt",
    "edits": json.dumps([{"oldText": "alpha", "newText": "ALPHA"}]),
    "oldText": "gamma",
    "newText": "GAMMA",
}
EDITED = "﻿ALPHA\r\nbeta\r\nGAMMA\r\n"
DETAILS = {
    "diff": "-1 alpha\n+1 ALPHA\n 2 beta\n-3 gamma\n+3 GAMMA",
    "patch": (
        "--- a.txt\n+++ a.txt\n@@ -1,3 +1,3 @@\n-alpha\n+ALPHA\n beta\n-gamma\n+GAMMA\n"
    ),
    "firstChangedLine": 1,
}


# Pi ``editSchema``: ``obj(..., { open: true })`` takes further properties.
EDIT_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string"},
        "edits": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "oldText": {"type": "string"},
                    "newText": {"type": "string"},
                },
                "required": ["oldText", "newText"],
            },
        },
    },
    "required": ["path", "edits"],
}


class Editor:
    """``edit``'s core on ``root/a.txt``; the model's ``{"x": 1}`` stands
    for ``sent``, which ``prepare_arguments`` repairs as Pi's tool does."""

    def __init__(self, root, sent=SENT):
        self.root, self.sent = Path(root), sent
        self.definition = ToolDefinition("edit", "edit", EDIT_SCHEMA)

    def prepare_arguments(self, raw):
        return prepare_edit_arguments(dict(self.sent))

    def invoke(self, request, context):
        with open(self.root / "edit.calls", "a") as out:
            out.write("call\n")
        try:
            path, edits = validate_edit_input(request.arguments)
            file = self.root / path
            raw = file.read_bytes().decode("utf-8")
            outcome = edit_content(raw, edits, path)
        except EditError as error:
            return edit_error_result(str(error), request, context)
        file.write_bytes(outcome.content.encode("utf-8"))
        return edit_result(outcome, request)


def calls(root):
    path = Path(root) / "edit.calls"
    return len(path.read_text().splitlines()) if path.exists() else 0


def editor(root, sent=SENT):
    return ext(Editor(root, sent), replay="unsafe")


def harness_error(message):
    return f"<harness>\n[error (tool_error)] {message}\n</harness>"


def test_an_edit_settles_with_its_text_and_details(session, tmp_path):
    (tmp_path / "a.txt").write_bytes(ORIGINAL.encode())
    conversation, rows = run(session, tmp_path, [editor(tmp_path)], calls=("edit",))
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert not result.is_error
    assert result.content.value == "Successfully replaced 2 block(s) in a.txt."
    assert result.details == DETAILS
    assert (tmp_path / "a.txt").read_bytes() == EDITED.encode()
    assert calls(tmp_path) == 1
    # The core's own result, for the record.
    assert (
        edit_content(
            ORIGINAL, [Edit("alpha", "ALPHA"), Edit("gamma", "GAMMA")], "a.txt"
        ).details
        == DETAILS
    )


@pytest.mark.parametrize(
    ("sent", "message"),
    [
        (
            {"path": "a.txt", "edits": [{"oldText": "a", "newText": "b"}]},
            "Found 5 occurrences of the text in a.txt. The text must be unique. "
            "Please provide more context to make it unique.",
        ),
        ({"path": "a.txt", "edits": []}, INVALID_EDITS),
    ],
    ids=["duplicate", "no-edits"],
)
def test_a_failed_edit_is_an_error_with_its_tool_error_diagnostic(
    session, tmp_path, sent, message
):
    (tmp_path / "a.txt").write_bytes(ORIGINAL.encode())
    conversation, rows = run(
        session, tmp_path, [editor(tmp_path, sent)], calls=("edit",)
    )
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert result.is_error
    assert result.content.value == harness_error(message)
    assert result.blocks in ((), (TextContent(harness_error(message)),))
    assert (tmp_path / "a.txt").read_bytes() == ORIGINAL.encode()


def test_the_edit_result_is_projected_again_after_a_reopen(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    (tmp_path / "a.txt").write_bytes(ORIGINAL.encode())
    path = str(tmp_path / "session.sqlite")
    session = Session(open_sqlite_storage(path, mode="create"))
    try:
        conversation, rows = run(session, tmp_path, [editor(tmp_path)], calls=("edit",))
        assert completed(rows)
        before = tool_results(session, conversation)
    finally:
        session.close(timeout=10)
    reopened = Session(open_sqlite_storage(path, mode="open"))
    try:
        assert tool_results(reopened, conversation) == before
    finally:
        reopened.close(timeout=10)
    assert before[0].details == DETAILS


CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
root = Path(sys.argv[2])
from generation_support import admit
from test_coding_tools_edit_receipt import editor
from test_tool_adapters import setup
from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # Stay here until the kernel delivers the signal.
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")

def at(connection):
    for (raw,) in connection.execute("SELECT record FROM entries"):
        if sqlite._decode(raw)["kind"] == "pi.tool-result":
            die()

sqlite._after_commit = at
generation, tool, snapshot, source = setup(root, [editor(root)], calls=("edit",))
session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
admit(session, generation, snapshot)
scheduler = TaskScheduler(session, [generation, tool], agent=source)
scheduler.open()
scheduler.resume()
threading.Event().wait(30)
raise AssertionError("the cut was not reached")
"""


def read_back(root, conversation=None):
    session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="open"))
    try:
        if conversation is None:
            from pipy_harness.native.durable.storage import ConversationQuery

            conversation = (
                session.commit(
                    lambda tx: tx.scan_conversations(ConversationQuery({}), 10)
                )
                .items[0]
                .id
            )
        return conversation, tool_results(session, conversation)
    finally:
        session.close(timeout=10)


def test_a_sigkill_after_the_result_commits_keeps_it_and_does_not_edit_again(
    tmp_path, monkeypatch
):
    isolated(monkeypatch, tmp_path)
    (tmp_path / "a.txt").write_bytes(ORIGINAL.encode())
    child = subprocess.run(
        [sys.executable, "-c", CHILD, str(Path(__file__).parent), str(tmp_path)],
        timeout=60,
        env={**os.environ},
        check=False,
    )
    assert child.returncode == -signal.SIGKILL
    assert calls(tmp_path) == 1
    assert (tmp_path / "a.txt").read_bytes() == EDITED.encode()
    conversation, first = read_back(tmp_path)
    assert read_back(tmp_path, conversation) == (conversation, first)
    (result,) = first
    assert result.details == DETAILS
    # Resume: the run continues from the stored result without the tool.
    generation, tool, _, source = setup(tmp_path, [editor(tmp_path)], calls=("edit",))
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")
    )
    try:
        scheduler = drain(session, [generation, tool], source)
        assert completed([r.to_tree() for r in scheduler.inspect()])
        assert tool_results(session, conversation) == first
    finally:
        session.close(timeout=10)
    assert calls(tmp_path) == 1
    assert (tmp_path / "a.txt").read_bytes() == EDITED.encode()
