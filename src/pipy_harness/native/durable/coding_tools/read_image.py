"""``read``'s image result (DE33a).

Ported from Pi durable ``src/tools/read.ts`` (1.12.0 bridge, B16):
``readImage``, ``imageModel`` and ``imageError``. The result is one image
block, given as output and as structured output (code mode's value of
``read``, bridge U53), and what happened to the image is an ``image`` info
diagnostic; a refusal is an error result without output and with an
``unsupported_image`` error diagnostic. A model without image input gets
the image too: the provider request shows it a placeholder, decided per
request, and ``details`` names the model for UIs, so the stored result stays
right after a switch to a model with image input.

Native tool results have no diagnostics field: ``as_tool_result`` reports
the diagnostics through the tool context, which the durable projection
renders after the content in its ``<harness>`` block (DE13b). The change
check around the reads (``changed while it was read``) belongs to the
``read`` tool (DE33c, ``read.py``), which owns the reader and also returns
its text result as a :class:`ReadResult`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from pipy_harness.native.agent.content import ImageContent, TextContent
from pipy_harness.native.agent.tool_details import NO_TOOL_DETAILS
from pipy_harness.native.tools.base import (
    ToolContext,
    ToolExecutionResult,
    ToolRequest,
)
from pipy_harness.native.tools.truncate import format_size

from .image import ByteSource, image_dimensions
from .image_processor import (
    DEFAULT_IMAGE_LIMITS,
    INLINE_IMAGE_TYPES,
    ImageLimits,
    ImageProcessor,
    base64_length,
    to_base64,
)

Severity = Literal["info", "warning", "error"]

READ_STRUCTURED_OUTPUT_SCHEMA: dict[str, Any] = {
    "anyOf": [
        {"type": "string"},
        {
            "type": "object",
            "properties": {
                "type": {"const": "image"},
                "data": {"type": "string"},
                "mimeType": {"type": "string"},
            },
            "required": ["type", "data", "mimeType"],
        },
    ]
}
"""What programs such as code mode scripts get from ``read`` (Pi
``readStructuredOutputSchema``, bridge U53): a text file's text, or the
image block of an image. The ``read`` tool (DE33c) declares it."""


@dataclass(frozen=True, slots=True)
class ToolDiagnostic:
    """Pi ``ToolDiagnostic``; Pi's ``warn`` is native's ``warning``."""

    severity: Severity
    message: str
    code: str | None = None


@dataclass(frozen=True, slots=True)
class ReadResult:
    """What a coding tool returns, before it becomes a native result:
    Pi's ``output`` blocks, ``structuredOutput`` (``None`` for none),
    ``details`` (``None`` for none), ``diagnostics`` and ``isError``."""

    output: tuple[TextContent | ImageContent, ...] = ()
    structured: Any = None
    diagnostics: tuple[ToolDiagnostic, ...] = ()
    is_error: bool = False
    details: Any = None


@dataclass(frozen=True, slots=True)
class ImageModel:
    """What the conversation's model takes (Pi ``ImageModel``): its image
    limits, and its id if it has no image input."""

    unsupported_by: str | None = None
    limits: ImageLimits = field(default=DEFAULT_IMAGE_LIMITS)

    @classmethod
    def of(cls, spec: Any | None) -> ImageModel:
        """The image input of a native model spec (its ``input``). Native
        models declare no per-model image limits, so the limits are the
        defaults; without a model it takes images within the defaults, as
        Pi's ``imageModel`` without a resolvable model."""

        if spec is None:
            return cls()
        return cls(None if "image" in tuple(spec.input) else spec.model_id)


def read_description_formats(processor: ImageProcessor | object | None) -> str:
    """The image formats ``read``'s description lists: BMP only with a
    processor, which converts it."""

    if processor is None:
        return "jpg, png, gif, webp"
    return "jpg, png, gif, webp, bmp"


def read_image(
    source: ByteSource,
    path: str,
    mime_type: str,
    processor: ImageProcessor | None,
    model: ImageModel,
) -> ReadResult:
    """One image block, prepared by ``processor`` or, without one, as it
    is when its format is inline and it fits the limits (its size checked
    before reading it, its dimensions from its header); otherwise an error
    result saying why (Pi ``readImage``)."""

    limits = model.limits
    size = source.size
    notes: list[str] = []
    if processor is not None:
        prepared = processor.prepare(source.read(0, size), mime_type, limits)
        if prepared is None:
            return _image_error(
                f"{path} is an image ({mime_type}) that cannot be prepared for the model"
            )
        data, shown_type = prepared.data, prepared.mime_type
        if prepared.converted_from is not None:
            notes.append(
                f"Converted from {prepared.converted_from} to {prepared.mime_type}."
            )
        if prepared.resized is not None:
            (from_w, from_h), (to_w, to_h) = (
                prepared.resized.from_size,
                prepared.resized.to_size,
            )
            notes.append(
                f"Resized from {from_w}x{from_h} to {to_w}x{to_h}. Multiply "
                f"coordinates by {_to_fixed_2(from_w / to_w)} to map them to the original."
            )
    else:
        if mime_type not in INLINE_IMAGE_TYPES:
            return _image_error(
                f"{path} is an image ({mime_type}) that needs converting, "
                "and no image processor is configured"
            )
        unshrinkable = "and no image processor is configured to shrink it"
        if base64_length(size) > limits.max_bytes:
            return _image_error(
                f"{path} is an image ({mime_type}) of {format_size(size)}, "
                f"too large to send, {unshrinkable}"
            )
        raw = source.read(0, size)
        dimensions = image_dimensions(raw, mime_type)
        if dimensions is None:
            return _image_error(
                f"{path} is an image ({mime_type}) whose size cannot be read"
            )
        width, height = dimensions
        if width > limits.max_width or height > limits.max_height:
            return _image_error(
                f"{path} is an image ({mime_type}) of {width}x{height}, larger than "
                f"{limits.max_width}x{limits.max_height}, {unshrinkable}"
            )
        data, shown_type = to_base64(raw), mime_type
    message = " ".join([f"Read image file {path} [{shown_type}].", *notes])
    return ReadResult(
        output=(ImageContent(data, shown_type),),
        structured={"type": "image", "data": data, "mimeType": shown_type},
        diagnostics=(ToolDiagnostic("info", message, code="image"),),
        details=None
        if model.unsupported_by is None
        else {"imageUnsupportedByModel": model.unsupported_by},
    )


def _image_error(message: str) -> ReadResult:
    return ReadResult(
        is_error=True,
        diagnostics=(ToolDiagnostic("error", message, code="unsupported_image"),),
    )


def _to_fixed_2(value: float) -> str:
    """JavaScript ``toFixed(2)``: the exact binary value rounded half up."""

    return str(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def as_tool_result(
    result: ReadResult, request: ToolRequest, context: ToolContext
) -> ToolExecutionResult:
    """``result`` as a native tool result: the diagnostics are reported
    through ``context`` in order, an image is the result's one block, text
    alone is its (unsigned) output text, and the structured value and the
    details are set when there are some."""

    for diagnostic in result.diagnostics:
        context.report_diagnostic(
            severity=diagnostic.severity,
            message=diagnostic.message,
            code=diagnostic.code,
        )
    extra: dict[str, Any] = {}
    if result.structured is not None:
        extra["structured_content"] = result.structured
    imaged = any(isinstance(block, ImageContent) for block in result.output)
    text = "\n".join(b.text for b in result.output if isinstance(b, TextContent))
    return ToolExecutionResult(
        tool_request_id=request.tool_request_id,
        output_text=text,
        is_error=result.is_error,
        provider_correlation_id=request.provider_correlation_id,
        blocks=result.output if imaged else (),
        details=NO_TOOL_DETAILS if result.details is None else result.details,
        **extra,
    )


__all__ = [
    "READ_STRUCTURED_OUTPUT_SCHEMA",
    "ImageModel",
    "ReadResult",
    "ToolDiagnostic",
    "as_tool_result",
    "read_description_formats",
    "read_image",
]
