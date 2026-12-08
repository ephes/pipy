"""Image fixtures for the durable coding tools (DE33a), ported from Pi
durable 1.5.0 ``test/tools-images.test.ts`` (pin ``f9a26365``).

PNG, GIF, BMP and WebP headers are built from bytes, so they need no image
library; JPEG fixtures and decoding need Pillow (the ``images`` extra).
"""

from __future__ import annotations

import base64
import io
import random
import struct
import zlib

Rgb = tuple[int, int, int]


def png_rgba(rgba: bytes, width: int, height: int) -> bytes:
    """A PNG of RGBA pixels, encoded without an image library."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    stride = width * 4
    raw = b"".join(b"\x00" + rgba[y * stride : (y + 1) * stride] for y in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def pixels(width: int, height: int) -> bytes:
    """Red RGBA pixels with a green top-left pixel (Pi ``pixels``)."""

    rgba = bytearray(b"\xff\x00\x00\xff" * (width * height))
    rgba[0:4] = b"\x00\xff\x00\xff"
    return bytes(rgba)


def png(width: int, height: int) -> bytes:
    return png_rgba(pixels(width, height), width, height)


def noisy_png(width: int, height: int) -> bytes:
    """Opaque noise, which neither PNG nor JPEG compresses well."""

    rgba = bytearray(random.Random(1).randbytes(width * height * 4))
    rgba[3::4] = b"\xff" * (width * height)
    return png_rgba(bytes(rgba), width, height)


def blocks(colors: list[list[Rgb]], block: int) -> tuple[bytes, int, int]:
    """RGBA pixels of ``block``-pixel squares coloured row by row."""

    width, height = len(colors[0]) * block, len(colors) * block
    rgba = bytearray(width * height * 4)
    for y in range(height):
        for x in range(width):
            r, g, b = colors[y // block][x // block]
            rgba[(y * width + x) * 4 : (y * width + x) * 4 + 4] = bytes((r, g, b, 255))
    return bytes(rgba), width, height


def jpeg_rgba(rgba: bytes, width: int, height: int) -> bytes:
    from PIL import Image

    image = Image.frombytes("RGBA", (width, height), rgba).convert("RGB")
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=95)
    return out.getvalue()


def jpeg(width: int, height: int) -> bytes:
    return jpeg_rgba(pixels(width, height), width, height)


def bmp(width: int, height: int) -> bytes:
    """A 24-bit BMP, which providers do not take inline (Pi ``bmp``)."""

    row = -(-(width * 3) // 4) * 4
    data = bytearray(54 + row * height)
    data[0:2] = b"BM"
    struct.pack_into("<I", data, 2, len(data))
    struct.pack_into("<I", data, 10, 54)
    struct.pack_into("<I", data, 14, 40)
    struct.pack_into("<i", data, 18, width)
    struct.pack_into("<i", data, 22, height)
    struct.pack_into("<H", data, 26, 1)
    struct.pack_into("<H", data, 28, 24)
    struct.pack_into("<I", data, 34, row * height)
    for y in range(height):
        for x in range(width):
            data[54 + y * row + x * 3 : 54 + y * row + x * 3 + 3] = b"\x00\x00\xff"
    return bytes(data)


GIF_1X1 = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")


def gif(width: int = 1, height: int = 1) -> bytes:
    """A 1x1 GIF whose logical screen says ``width`` by ``height``."""

    data = bytearray(GIF_1X1)
    struct.pack_into("<HH", data, 6, width, height)
    return bytes(data)


def tiff(orientation: int, little: bool) -> bytes:
    """A TIFF header whose first directory holds only Orientation."""

    order = "<" if little else ">"
    data = bytearray(26)
    data[0:2] = b"II" if little else b"MM"
    struct.pack_into(order + "H", data, 2, 42)
    struct.pack_into(order + "I", data, 4, 8)
    struct.pack_into(order + "H", data, 8, 1)
    struct.pack_into(order + "H", data, 10, 0x0112)
    struct.pack_into(order + "H", data, 12, 3)
    struct.pack_into(order + "I", data, 14, 1)
    struct.pack_into(order + "H", data, 18, orientation)
    return bytes(data)


EXIF_HEADER = b"Exif\x00\x00"


def with_orientation(
    jpeg_bytes: bytes, orientation: int, *, little: bool = False, app0: bool = False
) -> bytes:
    """``jpeg_bytes`` with an EXIF APP1 segment, after an APP0 when asked."""

    exif = EXIF_HEADER + tiff(orientation, little)
    app1 = b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif
    jfif = bytes(
        [0xFF, 0xE0, 0, 16, 0x4A, 0x46, 0x49, 0x46, 0, 1, 1, 0, 0, 1, 0, 1, 0, 0]
    )
    return jpeg_bytes[:2] + (jfif if app0 else b"") + app1 + jpeg_bytes[2:]


def webp_with_orientation(orientation: int, prefixed: bool) -> bytes:
    """A RIFF WebP with a dummy ``VP8 `` chunk and an ``EXIF`` chunk."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        padding = b"\x00" if len(data) % 2 else b""
        return kind + struct.pack("<I", len(data)) + data + padding

    exif = (EXIF_HEADER if prefixed else b"") + tiff(orientation, True)
    body = b"WEBP" + chunk(b"VP8 ", b"\x01\x02\x03") + chunk(b"EXIF", exif)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def decoded(data: str) -> tuple[int, int, bytes]:
    """Width, height and RGBA pixels of base64 image data (Pillow)."""

    from PIL import Image

    with Image.open(io.BytesIO(base64.b64decode(data))) as image:
        rgba = image.convert("RGBA")
        return rgba.width, rgba.height, rgba.tobytes()


class CountingSource:
    """A byte source that records the largest read and calls ``on_read``."""

    def __init__(self, data: bytes, on_read=None):
        self.data, self.on_read, self.largest = data, on_read, 0

    @property
    def size(self) -> int:
        return len(self.data)

    def read(self, offset: int, length: int) -> bytes:
        self.largest = max(self.largest, length)
        if self.on_read is not None:
            self.on_read(offset, length)
        return self.data[offset : offset + length]
