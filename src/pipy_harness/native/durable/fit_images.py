"""Fit the images of tool results before they are stored (bridge B38).

Adapted from Pi durable 1.12.0 (``145f6b3a``) ``src/images/fit.ts``
(``fitImages``, ``createFitImagesExtension``), MIT Copyright (c) 2025 Mario
Zechner; see UPSTREAM-LICENSE.txt.

A provider refuses a request with an image that is too large or damaged. Such
an image from an MCP server, an extension or a script's ``image()`` would stay
in the conversation and make every later request fail. The ``fit-images``
extension therefore changes the result before its commit, so the transcript
and the provider's prompt cache never change later. The same Pillow steps as
in the ordinary session do the work (``native.image_process``).

Native differences: the limits are Pi's defaults, since pipy's models declare
none; the notes are text blocks behind the image, as in the ordinary session,
not a diagnostic; ``images.autoResize`` turns the resizing off; and without
Pillow (an optional extra) images stay as they are.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import TYPE_CHECKING, Any

from pipy_harness.native.agent.content import (
    ImageContent,
    ProductContent,
    TextContent,
    ToolResultBlock,
    tool_result_text,
)
from pipy_harness.native.agent.loop_policy import AgentToolResultTransform

from .generation_transport import owned_call
from .registry import Extension, Hook

if TYPE_CHECKING:
    from pipy_harness.native.agent.messages import AgentToolResultMessage

    from .hooks import ToolHookCall

FIT_IMAGES_EXTENSION = "pipy.fit-images"


def fit_images(
    blocks: Iterable[ToolResultBlock], *, auto_resize: bool = True
) -> tuple[ToolResultBlock, ...] | None:
    """The blocks with each image as a provider takes it, or ``None`` when
    nothing changed. An image that cannot be prepared is left out with a
    note: kept, it would make every later request fail."""
    from pipy_harness.native.image_process import (
        ProcessedImage,
        decode_base64,
        process_image_or_omission,
    )

    fitted: list[ToolResultBlock] = []
    changed = False
    for block in blocks:
        if not isinstance(block, ImageContent):
            fitted.append(block)
            continue
        found = process_image_or_omission(
            decode_base64(block.data), block.mime_type, auto_resize=auto_resize
        )
        if not isinstance(found, ProcessedImage) or not found.data:
            text = found if isinstance(found, str) else "[Image omitted: no data.]"
            fitted.append(TextContent(text))
            changed = True
            continue
        same = found.data == block.data and found.mime_type == block.mime_type
        if same and not found.hints:
            fitted.append(block)
            continue
        fitted.append(ImageContent(found.data, found.mime_type))
        if found.hints:
            fitted.append(TextContent("\n".join(found.hints)))
        changed = True
    return tuple(fitted) if changed else None


def fit_images_extension(
    auto_resize: Callable[[], bool] = lambda: True,
    only: Mapping[str, Callable[[], bool] | None] | None = None,
) -> Extension[Any]:
    """An ``afterTool`` hook that fits the images of every result the model
    gets. Install it last: hooks before it see the images unfitted. Nested
    calls' results go to the calling program and stay as they are, and so do
    with ``only`` those of the tools it does not name; its values are each
    named tool's own ``auto_resize``."""

    async def after_tool(
        call: ToolHookCall, result: AgentToolResultMessage, _api: object, _ctx: object
    ) -> AgentToolResultTransform | None:
        from pipy_harness.native.image_process import pillow_available

        blocks = result.blocks
        if (
            call.parent is not None
            or (only is not None and call.name not in only)
            or not any(isinstance(block, ImageContent) for block in blocks)
            or not pillow_available()
        ):
            return None
        resize = ((only or {}).get(call.name) or auto_resize)()
        fitted = await owned_call(lambda: fit_images(blocks, auto_resize=resize))
        if fitted is None:
            return None
        images = any(isinstance(block, ImageContent) for block in fitted)
        return AgentToolResultTransform(
            ProductContent(tool_result_text(fitted)),
            structured_content=result.structured_content,
            blocks=fitted if images else (),
        )

    return Extension(
        FIT_IMAGES_EXTENSION, hooks=(Hook("pi.tool", {"afterTool": after_tool}),)
    )


__all__ = ["FIT_IMAGES_EXTENSION", "fit_images", "fit_images_extension"]
