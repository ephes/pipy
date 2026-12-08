"""EXIF orientation of JPEG and WebP files, read from the bytes (DE33a).

Ported from Pi durable 1.5.0 ``src/images/exif.ts`` (pin ``f9a26365``):
the first image file directory of a JPEG's APP1 ``Exif`` segment or of a
WebP's ``EXIF`` chunk (with or without the ``Exif\\0\\0`` prefix), without
decoding the image. Which orientation counts is Pi's rule, not Pillow's.
"""

from __future__ import annotations

from typing import Literal


def exif_orientation(data: bytes) -> int:
    """The EXIF orientation of a JPEG or WebP, 1 to 8; 1 when absent or
    unreadable."""

    tiff = _tiff_start(data)
    if tiff < 0 or tiff + 8 > len(data):
        return 1
    little = data[tiff : tiff + 2] == b"II"
    order: Literal["little", "big"] = "little" if little else "big"

    def u16(at: int) -> int:
        return int.from_bytes(data[at : at + 2].ljust(2, b"\x00"), order)

    def u32(at: int) -> int:
        return int.from_bytes(data[at : at + 4].ljust(4, b"\x00"), order)

    directory = tiff + u32(tiff + 4)
    if directory + 2 > len(data):
        return 1
    for index in range(u16(directory)):
        entry = directory + 2 + index * 12
        if entry + 12 > len(data):
            return 1
        # Tag 0x0112 is Orientation, a SHORT whose value sits in the entry.
        if u16(entry) == 0x0112:
            value = u16(entry + 8)
            return value if 1 <= value <= 8 else 1
    return 1


def _tiff_start(data: bytes) -> int:
    """Where the TIFF header of a JPEG's APP1 or a WebP's EXIF chunk
    starts; -1 when there is none."""

    if data[:2] == b"\xff\xd8":
        offset = 2
        while offset + 4 <= len(data):
            if data[offset] != 0xFF:
                return -1
            marker = data[offset + 1]
            if marker == 0xFF:
                offset += 1
                continue
            if marker == 0xE1 and _is_exif_header(data, offset + 4):
                return offset + 10
            offset += 2 + int.from_bytes(data[offset + 2 : offset + 4], "big")
        return -1
    if data[0:4] == b"RIFF" and data[8:12] == b"WEBP":
        offset = 12
        while offset + 8 <= len(data):
            size = int.from_bytes(data[offset + 4 : offset + 8], "little")
            # Some WebP files prefix the TIFF header with "Exif\0\0".
            if data[offset : offset + 4] == b"EXIF":
                return offset + 14 if _is_exif_header(data, offset + 8) else offset + 8
            # RIFF chunks are padded to an even size.
            offset += 8 + size + size % 2
    return -1


def _is_exif_header(data: bytes, offset: int) -> bool:
    return data[offset : offset + 6] == b"Exif\x00\x00"


__all__ = ["exif_orientation"]
