"""DE33a: a durable coding tool's image result round-trips through its receipt.

Pi durable 1.5.0 (pin ``f9a26365``) ``read.ts`` ``readImage`` returns one
image block as output and structured output, and says what happened as an
``image`` info diagnostic (``unsupported_image`` error for a refusal); the
Harness appends the rendered diagnostics after the content
(``harness/tool.ts`` ``appendToolResult``). Native reports the diagnostics
through the tool context and stores the result (DE13b, P15 S4); here a
registry tool built on the DE33a image result settles over Memory and
SQLite, is projected again after a reopen, carries its image into the next
provider request, and survives a SIGKILL right after its result commits
without running again.
"""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import generation_support
import pytest
from coding_images_support import bmp, png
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

from pipy_harness.native.agent.content import ImageContent, TextContent
from pipy_harness.native.durable.coding_tools.image import (
    BytesSource,
    detect_supported_image_mime_type_of,
)
from pipy_harness.native.durable.coding_tools.image_processor import to_base64
from pipy_harness.native.durable.coding_tools.read_image import (
    READ_STRUCTURED_OUTPUT_SCHEMA,
    ImageModel,
    as_tool_result,
    read_image,
)
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

SCHEMA = {"type": "object", "properties": {"x": {"type": "integer"}}}
PNG = png(8, 6)
PLACEHOLDER_NOTE = (
    " The current model does not support images; it sees a placeholder instead."
)
VISION = replace(generation_support.SPEC, input=("text", "image"))


def shown(vision):
    note = "" if vision else PLACEHOLDER_NOTE
    return f"<harness>\n[info (image)] Read image file [image/png].{note}\n</harness>"


class Look:
    """Reads ``root/<file>`` as ``read``'s image branch does, counting calls."""

    def __init__(self, root, file="a.png"):
        self.root, self.file = Path(root), file
        self.definition = ToolDefinition(
            "look", "look", SCHEMA, output_schema=READ_STRUCTURED_OUTPUT_SCHEMA
        )

    def invoke(self, request, context):
        with open(self.root / "look.calls", "a") as out:
            out.write("call\n")
        source = BytesSource((self.root / self.file).read_bytes())
        mime_type = detect_supported_image_mime_type_of(source)
        # The model the fixture generation runs (``generation_support.SPEC``).
        model = ImageModel.of(generation_support.SPEC)
        result = read_image(source, self.file, mime_type, None, model)
        return as_tool_result(result, request, context)


def calls(root):
    path = Path(root) / "look.calls"
    return len(path.read_text().splitlines()) if path.exists() else 0


def provider_bodies(root):
    with closing(sqlite3.connect(Path(root) / "effects.sqlite")) as db:
        return [json.loads(r[0]) for r in db.execute("SELECT body FROM providers")]


def look(root, file="a.png"):
    return ext(Look(root, file), replay="unsafe")


@pytest.mark.parametrize("vision", [False, True], ids=["text-only", "vision"])
def test_an_image_result_settles_with_its_block_and_diagnostic(
    session, tmp_path, monkeypatch, vision
):
    if vision:
        monkeypatch.setattr(generation_support, "SPEC", VISION)
    (tmp_path / "a.png").write_bytes(PNG)
    conversation, rows = run(session, tmp_path, [look(tmp_path)], calls=("look",))
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert not result.is_error
    assert result.content.value == shown(vision)
    image = ImageContent(to_base64(PNG), "image/png")
    assert result.blocks == (image, TextContent(shown(vision)))
    assert calls(tmp_path) == 1
    # The next provider request carries the image, or the placeholder for a
    # model without image input, and the rendered diagnostic.
    later = json.dumps(provider_bodies(tmp_path)[1])
    assert (to_base64(PNG) in later) is vision
    assert (
        "(tool image omitted: model does not support images)" in later
    ) is not vision
    assert json.dumps(shown(vision))[1:-1] in later


class Caller:
    """Calls ``look`` as a nested call and records what it got."""

    def __init__(self, root):
        self.root = Path(root)
        self.definition = ToolDefinition("caller", "caller", SCHEMA)

    def invoke(self, request, context):
        result = context.nested_tools.execute("look", {"x": 1})
        (self.root / "nested.json").write_text(
            json.dumps(
                {"is_error": result.is_error, "structured": result.structured_content}
            )
        )
        return ToolExecutionResult(
            request.tool_request_id,
            "called",
            provider_correlation_id=request.provider_correlation_id,
        )


def test_the_structured_image_value_keeps_the_read_contract(session, tmp_path):
    (tmp_path / "a.png").write_bytes(PNG)
    tools = [look(tmp_path), ext(Caller(tmp_path), replay="unsafe")]
    conversation, rows = run(session, tmp_path, tools, calls=("caller",))
    assert completed(rows)
    # A value that broke the declared schema would make the nested call an
    # ``invalid_structured_output`` error without the value (DE24d).
    data = to_base64(PNG)
    assert json.loads((tmp_path / "nested.json").read_text()) == {
        "is_error": False,
        "structured": {"type": "image", "data": data, "mimeType": "image/png"},
    }


def test_a_refused_image_keeps_its_error_diagnostic_and_no_image(session, tmp_path):
    (tmp_path / "a.bmp").write_bytes(bmp(4, 4))
    conversation, rows = run(
        session, tmp_path, [look(tmp_path, "a.bmp")], calls=("look",)
    )
    assert completed(rows)
    (result,) = tool_results(session, conversation)
    assert result.is_error
    assert result.content.value == (
        "<harness>\n[error (unsupported_image)] a.bmp is an image (image/bmp) "
        "that needs converting, and no image processor is configured\n</harness>"
    )
    assert not any(isinstance(b, ImageContent) for b in result.blocks)


def test_the_image_result_is_projected_again_after_a_reopen(tmp_path, monkeypatch):
    isolated(monkeypatch, tmp_path)
    (tmp_path / "a.png").write_bytes(PNG)
    path = str(tmp_path / "session.sqlite")
    session = Session(open_sqlite_storage(path, mode="create"))
    try:
        conversation, rows = run(session, tmp_path, [look(tmp_path)], calls=("look",))
        assert completed(rows)
        before = tool_results(session, conversation)
    finally:
        session.close(timeout=10)
    reopened = Session(open_sqlite_storage(path, mode="open"))
    try:
        assert tool_results(reopened, conversation) == before
    finally:
        reopened.close(timeout=10)
    assert before[0].blocks[0] == ImageContent(to_base64(PNG), "image/png")


CHILD = r"""
import os, signal, sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
root = Path(sys.argv[2])
from generation_support import admit
from test_coding_tools_image_receipt import look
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
generation, tool, snapshot, source = setup(root, [look(root)], calls=("look",))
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


def test_a_sigkill_after_the_result_commits_keeps_it_and_does_not_run_again(
    tmp_path, monkeypatch
):
    isolated(monkeypatch, tmp_path)
    (tmp_path / "a.png").write_bytes(PNG)
    child = subprocess.run(
        [sys.executable, "-c", CHILD, str(Path(__file__).parent), str(tmp_path)],
        timeout=60,
        env={**os.environ},
        check=False,
    )
    assert child.returncode == -signal.SIGKILL
    assert calls(tmp_path) == 1
    conversation, first = read_back(tmp_path)
    assert read_back(tmp_path, conversation) == (conversation, first)
    (result,) = first
    assert result.blocks[0] == ImageContent(to_base64(PNG), "image/png")
    assert result.content.value == shown(False)
    # Resume: the run continues from the stored result without the tool.
    generation, tool, _, source = setup(tmp_path, [look(tmp_path)], calls=("look",))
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
    assert json.dumps(shown(False))[1:-1] in json.dumps(provider_bodies(tmp_path)[-1])
