"""B38: images of tool results are fitted before they are stored.

Pi durable 1.12.0 (145f6b3a) ``src/images/fit.ts``: an oversized image is made
smaller, one that cannot be prepared is left out with a note, a result without
a changed image stays as it is, and nested calls' results are not touched.
"""

from __future__ import annotations

import asyncio
import base64
import io
from types import SimpleNamespace

import pytest
from report_routes import report_routes_reset, route  # noqa: F401 - autouse
from test_agent_generation import entries
from test_product_session import profile
from test_tool_boundaries import isolated
from test_tool_gates import Chat
from test_tool_hooks import model, tool_hooks
from test_tool_parks import definitions
from tool_support import CountedWire, database

from pipy_harness.durable_product_api import create_durable_product_session
from pipy_harness.durable_product_store import tool_definition
from pipy_harness.native import image_process
from pipy_harness.native.agent.content import (
    ImageContent,
    TextContent,
    tool_result_text,
)
from pipy_harness.native.durable.fit_images import fit_images, fit_images_extension
from pipy_harness.native.durable.inspection_read import conversations
from pipy_harness.native.durable.inspection_read import entries as all_entries
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.tool_execution import (
    ToolRegistration,
    builtin_registrations,
)
from pipy_harness.native.settings import SettingsManager
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult
from pipy_harness.product_durable import sdk_catalog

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
    ((hook),) = fit_images_extension().hooks
    after_tool = hook.handlers["afterTool"]
    call = SimpleNamespace(parent=object(), name="keyed")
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


def test_a_session_without_an_agent_fits_the_images_of_its_callers_tools(
    tmp_path, monkeypatch
):
    """An SDK caller's own tools, no extension: no agent selects hooks, the
    tool task runs its own. The built-in ``read`` fits its images itself."""
    isolated(monkeypatch, tmp_path)
    path = tmp_path / "product.sqlite"

    async def scenario():
        async with await create_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path, ("keyed",))),
            tools={
                **builtin_registrations(),
                "keyed": ToolRegistration(Painter([LARGE]), "test.painter", "1"),
            },
        ) as product:
            await product.submit("input")
            result = await product.resume()
            return result.inspection.outcome, product._store.tool

    database(tmp_path)
    outcome, tool = asyncio.run(asyncio.wait_for(scenario(), 60))
    assert outcome == "completed"
    storage = open_sqlite_storage(str(path), mode="open")
    try:
        (found,) = [
            row
            for conversation in conversations(storage)
            for entry in all_entries(storage, conversation["id"]).values()
            if (row := entry.to_tree())["kind"] == "pi.tool-result"
        ]
    finally:
        storage.close()
    image, note = model(found).blocks
    assert size_of(image) == (2000, 1000) and "3000x1500" in note.text
    ((hook),) = tool.own[0].hooks
    call = SimpleNamespace(parent=None, name="read")
    seen = SimpleNamespace(blocks=(LARGE,))
    assert asyncio.run(hook.handlers["afterTool"](call, seen, None, None)) is None
    assert tool_definition(None, tmp_path).own == ()


@pytest.mark.parametrize("resized", [True, False])
def test_the_sdks_setting_holds_for_its_callers_tools(tmp_path, monkeypatch, resized):
    """``images.autoResize``, read at each result as with an agent."""
    isolated(monkeypatch, tmp_path)
    settings = SettingsManager.for_workspace(tmp_path, project_trusted=False)
    now = [not resized]
    monkeypatch.setattr(settings, "get_image_auto_resize", lambda: now[0])
    painter = ToolRegistration(Painter([LARGE]), "test.painter", "1")
    catalog = sdk_catalog(tmp_path, {"keyed": painter}, None, None, "", settings)
    try:
        assert catalog.agent is None
        tool = tool_definition(catalog.tools, tmp_path)
    finally:
        catalog.close()
    now[0] = resized
    ((hook),) = tool.own[0].hooks
    call = SimpleNamespace(parent=None, name="keyed")
    result = SimpleNamespace(blocks=(LARGE,), structured_content=None)
    fitted = asyncio.run(hook.handlers["afterTool"](call, result, None, None))
    assert (fitted is not None) is resized
