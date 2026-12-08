"""Image limits and the image processor seam (DE33a).

Ported from Pi durable 1.5.0 ``src/tools/image-processor.ts`` (pin
``f9a26365``). ``prepare`` is synchronous: native tools run on a worker
thread already, so Pi's promise (for work off the event loop) has no use.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class ImageLimits:
    """Limits an image the model sees must keep (Pi ``ImageLimits``):
    pixels wide and high, and bytes of base64."""

    max_width: int
    max_height: int
    max_bytes: int


DEFAULT_IMAGE_LIMITS = ImageLimits(2000, 2000, int(4.5 * 1024 * 1024))
"""The coding agent's limits: 2000x2000 and 4.5 MiB of base64, below
Anthropic's 5 MB (Pi ``DEFAULT_IMAGE_LIMITS``)."""


@dataclass(frozen=True, slots=True)
class Resized:
    """An image's (width, height) before and after it was resized."""

    from_size: tuple[int, int]
    to_size: tuple[int, int]


@dataclass(frozen=True, slots=True)
class PreparedImage:
    """An image the model can take (Pi ``PreparedImage``): a supported
    format within the limits, as base64. ``resized`` is set when it was
    resized, ``converted_from`` (the original MIME type) when its format
    changed."""

    data: str
    mime_type: str
    resized: Resized | None = None
    converted_from: str | None = None


class ImageProcessor(Protocol):
    """Decodes, orients, resizes and re-encodes images so the model can
    take them (Pi ``ImageProcessor``); ``read`` uses one when given."""

    def prepare(
        self, data: bytes, mime_type: str, limits: ImageLimits
    ) -> PreparedImage | None:
        """The image prepared to fit ``limits``, or ``None`` when it cannot
        be decoded or made to fit."""
        ...


INLINE_IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
"""Formats every provider takes inline; others, such as BMP, need
converting."""


def to_base64(data: bytes) -> str:
    """Standard base64 of ``data``."""

    return base64.b64encode(data).decode("ascii")


def base64_length(byte_length: int) -> int:
    """The length of the base64 of ``byte_length`` bytes."""

    return -(-byte_length // 3) * 4


__all__ = [
    "DEFAULT_IMAGE_LIMITS",
    "INLINE_IMAGE_TYPES",
    "ImageLimits",
    "ImageProcessor",
    "PreparedImage",
    "Resized",
    "base64_length",
    "to_base64",
]
