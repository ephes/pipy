"""B38: images of tool results are fitted before they are stored.

Pi durable 1.12.0 (145f6b3a) ``src/images/fit.ts``: an oversized image is made
smaller, one that cannot be prepared is left out with a note, a result without
a changed image stays as it is, and nested calls' results are not touched.
"""

from __future__ import annotations

import base64
import io

import pytest
from report_routes import report_routes_reset, route  # noqa: F401 - autouse
from test_agent_generation import entries
from test_tool_boundaries import isolated
from test_tool_gates import Chat
from test_tool_hooks import model, tool_hooks
from test_tool_parks import definitions

from pipy_harness.native import image_process
from pipy_harness.native.agent.content import (
    ImageContent,
    TextContent,
    tool_result_text,
)
from pipy_harness.native.durable.fit_images import fit_images, fit_images_extension
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

Image = pytest.importorskip("PIL.Image")


def picture(size, kind="PNG"):
    raw = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(raw, kind)
    return base64.b64encode(raw.getvalue()).decode("ascii")


def size_of(block):
    return Image.open(io.BytesIO(base64.b64decode(block.data))).size


SMALL = ImageContent(picture((20, 10)), "image/png")
LARGE = ImageContent(picture((3000, 1500)), "image/png")
BROKEN = ImageContent(base64.b64encode(b"no image").decode("ascii"), "image/png")


class Painter:
    """A tool whose result is ``blocks``."""

    def __init__(self, blocks):
        self.blocks = tuple(blocks)
        self.definition = ToolDefinition(
            "keyed",
            "paints",
            {"type": "object", "properties": {"x": {"type": "integer"}}},
        )

    def invoke(self, request, context):
        return ToolExecutionResult(
            request.tool_request_id,
            tool_result_text(self.blocks),
            provider_correlation_id=request.provider_correlation_id,
            blocks=self.blocks,
        )


@pytest.fixture(name="run", params=["memory", "sqlite"])
def run_fixture(tmp_path, monkeypatch, request):
    """One prompt whose call returns ``blocks``; its stored result."""
    isolated(monkeypatch, tmp_path)
    storage = (
        MemoryStorage()
        if request.param == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
    )
    chat = Chat(tmp_path, storage)

    def run(blocks, *extensions):
        chat.start(definitions=definitions(tmp_path, Painter(blocks), *extensions))
        assert chat.done() == "completed"
        (found,) = [
            row
            for row in entries(chat.session, chat.conversation)
            if row["kind"] == "pi.tool-result"
        ]
        return model(found)

    yield run
    chat.session.close(timeout=10)


def test_an_oversized_image_is_stored_smaller_with_its_scale(run):
    result = run([TextContent("shot"), LARGE], fit_images_extension())
    text, image, note = result.blocks
    assert text == TextContent("shot")
    assert size_of(image) == (2000, 1000)
    assert "3000x1500" in note.text and note.text in result.content.value


def test_an_image_that_cannot_be_prepared_is_left_out(run):
    result = run([TextContent("shot"), BROKEN], fit_images_extension())
    assert result.blocks == ()
    assert result.content.value == f"shot\n{image_process.RESIZE_FAILED}"
    assert not result.is_error


def test_a_fitting_image_stays_as_it_is(run):
    result = run([TextContent("shot"), SMALL], fit_images_extension())
    assert result.blocks == (TextContent("shot"), SMALL)


def test_without_resizing_or_without_pillow_a_large_image_stays(run, monkeypatch):
    monkeypatch.setattr(image_process, "pillow_available", lambda: False)
    assert run([LARGE], fit_images_extension()).blocks == (LARGE,)
    assert fit_images([LARGE], auto_resize=False) is None


def test_a_nested_calls_result_goes_to_its_program_unchanged():
    import asyncio
    from types import SimpleNamespace

    ((hook),) = fit_images_extension().hooks
    after_tool = hook.handlers["afterTool"]
    call = SimpleNamespace(parent=object())
    result = SimpleNamespace(blocks=(LARGE,))
    assert asyncio.run(after_tool(call, result, None, None)) is None


def test_earlier_hooks_images_are_fitted_too(run):
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.loop_policy import AgentToolResultTransform

    async def paints(call, result, api, context):
        return AgentToolResultTransform(ProductContent(""), blocks=(LARGE,))

    result = run(
        [TextContent("shot")], tool_hooks("a", afterTool=paints), fit_images_extension()
    )
    assert size_of(result.blocks[0]) == (2000, 1000)
