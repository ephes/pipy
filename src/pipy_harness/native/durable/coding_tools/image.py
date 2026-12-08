"""Image detection over a byte source and header dimensions (DE33a).

Ported from Pi durable 1.5.0 ``src/tools/image.ts`` (pin ``f9a26365``).
The whole-buffer rules are the native ``tools/image_mime`` ones, which are
Pi's ``detectSupportedImageMimeType``; this module adds the streamed form
that reads only a file's header and, for PNG, its chunk headers up to the
first ``acTL`` or ``IDAT``, in blocks of at most 64 KiB, so ``read`` can
refuse an image too large to send without reading it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pipy_harness.native.tools.image_mime import detect_supported_image_mime_type

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Bytes every check except the APNG chunk walk needs: BMP reads up to 29.
_HEADER_BYTES = 32
_BLOCK_BYTES = 64 * 1024


class ByteSource(Protocol):
    """Positional reads of a file of ``size`` bytes (Pi ``ByteSource``)."""

    @property
    def size(self) -> int: ...

    def read(self, offset: int, length: int) -> bytes:
        """Up to ``length`` bytes at ``offset``; fewer at the end."""
        ...


@dataclass(frozen=True, slots=True)
class BytesSource:
    """A byte source over bytes in memory."""

    data: bytes

    @property
    def size(self) -> int:
        return len(self.data)

    def read(self, offset: int, length: int) -> bytes:
        return self.data[offset : offset + length]


def detect_supported_image_mime_type_of(source: ByteSource) -> str | None:
    """``detect_supported_image_mime_type`` of a whole file, reading only
    its header and, for PNG, the chunk headers up to ``acTL`` or ``IDAT``."""

    header = source.read(0, _HEADER_BYTES)
    if not header.startswith(_PNG_SIGNATURE):
        return detect_supported_image_mime_type(header)
    if not _is_png(header) or _is_animated_png_of(source):
        return None
    return "image/png"


def _is_png(header: bytes) -> bool:
    return (
        len(header) >= 16
        and int.from_bytes(header[8:12], "big") == 13
        and header[12:16] == b"IHDR"
    )


def _is_animated_png_of(source: ByteSource) -> bool:
    """Pi ``isAnimatedPngOf``: the chunk walk over blocks of the file."""

    block = b""
    block_start = 0

    def at(offset: int, length: int) -> bytes:
        nonlocal block, block_start
        if offset < block_start or offset + length > block_start + len(block):
            block_start = offset
            block = source.read(offset, _BLOCK_BYTES)
        return block[offset - block_start : offset - block_start + length]

    size = source.size
    offset = len(_PNG_SIGNATURE)
    while offset + 8 <= size:
        chunk_header = at(offset, 8)
        chunk_type = chunk_header[4:8]
        if chunk_type == b"acTL":
            return True
        if chunk_type == b"IDAT":
            return False
        chunk_length = int.from_bytes(chunk_header[0:4].ljust(4, b"\x00"), "big")
        next_offset = offset + 8 + chunk_length + 4
        if next_offset <= offset or next_offset > size:
            return False
        offset = next_offset
    return False


def image_dimensions(data: bytes, mime_type: str) -> tuple[int, int] | None:
    """The (width, height) an image of ``mime_type`` declares in its header,
    without decoding it (Pi ``imageDimensions``): PNG's IHDR, GIF's screen,
    WebP's ``VP8 ``, ``VP8L`` or ``VP8X`` chunk, JPEG's first SOF segment.
    ``None`` when the header cannot be read."""

    if mime_type == "image/png":
        if len(data) < 24:
            return None
        return _u32be(data, 16), _u32be(data, 20)
    if mime_type == "image/gif":
        if len(data) < 10:
            return None
        return _u16le(data, 6), _u16le(data, 8)
    if mime_type == "image/webp":
        return _webp_dimensions(data)
    if mime_type == "image/jpeg":
        return _jpeg_dimensions(data)
    return None


def _webp_dimensions(data: bytes) -> tuple[int, int] | None:
    if len(data) < 30:
        return None
    kind = data[12:16]
    if kind == b"VP8 ":
        return _u16le(data, 26) & 0x3FFF, _u16le(data, 28) & 0x3FFF
    if kind == b"VP8L":
        bits = int.from_bytes(data[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if kind == b"VP8X":

        def uint24(offset: int) -> int:
            return _u16le(data, offset) + (_byte(data, offset + 2) << 16)

        return uint24(24) + 1, uint24(27) + 1
    return None


def _jpeg_dimensions(data: bytes) -> tuple[int, int] | None:
    offset = 2
    while offset + 9 <= len(data):
        if data[offset] != 0xFF:
            return None
        marker = data[offset + 1]
        if marker == 0xFF:
            offset += 1
            continue
        # SOF0 to SOF15, except DHT (C4), JPG (C8) and DAC (CC).
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            return _u16be(data, offset + 7), _u16be(data, offset + 5)
        offset += 2 + _u16be(data, offset + 2)
    return None


def _byte(data: bytes, offset: int) -> int:
    return data[offset] if 0 <= offset < len(data) else 0


def _u16le(data: bytes, offset: int) -> int:
    return _byte(data, offset) + (_byte(data, offset + 1) << 8)


def _u16be(data: bytes, offset: int) -> int:
    return (_byte(data, offset) << 8) + _byte(data, offset + 1)


def _u32be(data: bytes, offset: int) -> int:
    return (_u16be(data, offset) << 16) + _u16be(data, offset + 2)


__all__ = [
    "ByteSource",
    "BytesSource",
    "detect_supported_image_mime_type_of",
    "image_dimensions",
]
