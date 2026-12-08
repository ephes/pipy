"""The optional image processor on Pillow (DE33a).

Pi durable 1.5.0 ``src/images/index.ts`` (pin ``f9a26365``,
``createPhotonImages``) prepares images with Photon (Rust compiled to
WebAssembly). pipy uses Pillow, which the ``images`` extra installs; no
other dependency is added. ``pillow_images()`` gives ``None`` without
Pillow, so ``read`` then behaves as Pi's without a processor.

The algorithm is Pi's durable one (not the coding agent's of
``native/image_process.py``):

- The image is decoded first, so a damaged file is an error even when it
  would pass through.
- It is returned as it is when its format is inline, it is upright (EXIF
  orientation 1) and its dimensions and base64 length are within the
  limits (``<=``).
- Otherwise it is turned upright by its EXIF orientation (Pi's reading,
  ``exif.exif_orientation``), scaled to the maximum dimensions (JavaScript
  rounding, at least one pixel a side) and encoded as PNG, then as JPEG at
  qualities 80, 70, 55 and 40 (the JPEG qualities first for a JPEG source),
  then at 3/4 of the dimensions until the base64 fits or 1x1 does not.

Differences from Photon: only PNG, JPEG, GIF, WebP and BMP are decoded
(what detection admits); an image of more than Pillow's
``MAX_IMAGE_PIXELS`` pixels is not decoded (Photon has no such limit); the
filter is Pillow's Lanczos, so encoded bytes differ from Photon's. Pi's
Node worker thread (``createNodePhotonImages``) has no counterpart: native
tools already run on a worker thread.
"""

from __future__ import annotations

import io
import math
import warnings
from typing import TYPE_CHECKING

from .exif import exif_orientation
from .image_processor import (
    INLINE_IMAGE_TYPES,
    ImageLimits,
    PreparedImage,
    Resized,
    base64_length,
    to_base64,
)

if TYPE_CHECKING:
    from PIL.Image import Image

_DECODER_FORMATS = ("PNG", "JPEG", "GIF", "WEBP", "BMP")
_JPEG_QUALITIES = (80, 70, 55, 40)


class PillowImages:
    """An ``ImageProcessor`` on Pillow (Pi ``createPhotonImages``)."""

    def prepare(
        self, data: bytes, mime_type: str, limits: ImageLimits
    ) -> PreparedImage | None:
        try:
            return _prepare(data, mime_type, limits)
        except Exception:  # noqa: BLE001 - Pi returns undefined for any Photon error
            return None


def pillow_images() -> PillowImages | None:
    """The Pillow image processor, or ``None`` when Pillow cannot be
    imported."""

    try:
        import PIL.Image  # noqa: F401
    except ImportError:
        return None
    return PillowImages()


def _prepare(data: bytes, mime_type: str, limits: ImageLimits) -> PreparedImage | None:
    orientation = exif_orientation(data)
    image = _decode(data)
    if image is None:
        return None
    try:
        width, height = image.size
        if (
            mime_type in INLINE_IMAGE_TYPES
            and orientation == 1
            and width <= limits.max_width
            and height <= limits.max_height
            and base64_length(len(data)) <= limits.max_bytes
        ):
            return PreparedImage(to_base64(data), mime_type)
        upright = _upright(image, orientation)
        if upright is not image:
            image.close()
            image = upright
        width, height = image.size
        scale = min(1, limits.max_width / width, limits.max_height / height)
        target = (max(1, _js_round(width * scale)), max(1, _js_round(height * scale)))
        while True:
            encoded = _encode_within(
                image, target, limits.max_bytes, mime_type == "image/jpeg"
            )
            if encoded is not None:
                encoded_data, encoded_type = encoded
                return PreparedImage(
                    encoded_data,
                    encoded_type,
                    None
                    if target == (width, height)
                    else Resized((width, height), target),
                    None if encoded_type == mime_type else mime_type,
                )
            if target == (1, 1):
                return None
            target = (
                max(1, math.floor(target[0] * 0.75)),
                max(1, math.floor(target[1] * 0.75)),
            )
    finally:
        image.close()


def _decode(data: bytes) -> Image | None:
    """The first frame of ``data`` as RGBA, or ``None`` when it does not
    decode."""

    from PIL import Image as PILImage

    try:
        with warnings.catch_warnings():
            # Over MAX_IMAGE_PIXELS Pillow warns; treat it as a failure.
            warnings.simplefilter("error", PILImage.DecompressionBombWarning)
            with PILImage.open(io.BytesIO(data), formats=_DECODER_FORMATS) as opened:
                opened.load()
                return opened.convert("RGBA")
    except Exception:  # noqa: BLE001 - Photon throws for bytes it cannot decode
        return None


def _upright(image: Image, orientation: int) -> Image:
    """``image`` turned upright for EXIF ``orientation`` (mirror, then
    turn clockwise, as the EXIF definition says)."""

    from PIL.Image import Transpose

    method = {
        2: Transpose.FLIP_LEFT_RIGHT,
        3: Transpose.ROTATE_180,
        4: Transpose.FLIP_TOP_BOTTOM,
        5: Transpose.TRANSPOSE,
        6: Transpose.ROTATE_270,
        7: Transpose.TRANSVERSE,
        8: Transpose.ROTATE_90,
    }.get(orientation)
    return image if method is None else image.transpose(method)


def _encode_within(
    image: Image, size: tuple[int, int], max_bytes: int, jpeg_first: bool
) -> tuple[str, str] | None:
    """``image`` at ``size`` in the first encoding whose base64 fits
    ``max_bytes``: PNG, then JPEG at falling qualities, or the JPEG
    qualities first when ``jpeg_first``; ``None`` if none fits."""

    from PIL import Image as PILImage

    same = size == image.size
    scaled = image if same else image.resize(size, PILImage.Resampling.LANCZOS)
    try:
        candidates = [
            ("image/png", None),
            *(("image/jpeg", q) for q in _JPEG_QUALITIES),
        ]
        if jpeg_first:
            candidates = [*candidates[1:], candidates[0]]
        for mime_type, quality in candidates:
            encoded = _save(scaled, quality)
            if base64_length(len(encoded)) <= max_bytes:
                return to_base64(encoded), mime_type
        return None
    finally:
        if not same:
            scaled.close()


def _save(image: Image, quality: int | None) -> bytes:
    out = io.BytesIO()
    if quality is None:
        image.save(out, format="PNG")
    else:
        rgb = image.convert("RGB")
        try:
            rgb.save(out, format="JPEG", quality=quality)
        finally:
            rgb.close()
    return out.getvalue()


def _js_round(value: float) -> int:
    """JavaScript ``Math.round`` for a positive number (halves round up)."""

    return math.floor(value + 0.5)


__all__ = ["PillowImages", "pillow_images"]
