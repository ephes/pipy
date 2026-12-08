"""Chunked UTF-8 decoding equal to decoding the whole input (Pi ``env/decode.ts``).

Python's ``utf-8``/``replace`` decoder replaces each maximal invalid
subpart with one U+FFFD, as the WHATWG decoder Node uses does (DE32a pins
this against Node). Only a byte-order mark at the very start of the stream
is dropped; a U+FEFF after it is text.
"""

from __future__ import annotations

import codecs


def starts_with_bom(first_bytes: bytes) -> bool:
    """Whether decoding the whole input drops its first three bytes as a mark."""

    return first_bytes[:3] == b"\xef\xbb\xbf"


class StreamDecoder:
    """Decodes one stream chunk by chunk exactly like all of it at once."""

    def __init__(self) -> None:
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._started = False

    def decode(self, data: bytes | None = None) -> str:
        """Text for ``data``, holding back an incomplete character; ``None`` ends."""

        text = (
            self._decoder.decode(b"", final=True)
            if data is None
            else self._decoder.decode(data)
        )
        if self._started or text == "":
            return text
        self._started = True
        # U+FEFF encodes only as EF BB BF, so a leading one is exactly a mark.
        return text[1:] if text.startswith("﻿") else text


__all__ = ["StreamDecoder", "starts_with_bom"]
