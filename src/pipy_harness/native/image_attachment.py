"""User-directed ``@image:`` attachment loading for the pipy-native REPLs.

Both pipy-native REPL modes let a genuine user prompt attach a workspace image
with ``@image:<path>`` (``@img:`` is accepted as an alias). This module turns
those references into bounded, fail-closed, *provider-visible* image content
that multimodal provider adapters (Anthropic, OpenAI Responses, Google Gemini)
render as native image blocks — while keeping the user's literal prompt text
intact and keeping the raw image bytes out of the metadata-first archive.

Design boundaries:

- The path resolves like the ``read`` tool's (Pi ``resolveReadPath``, see
  :mod:`pipy_harness.native.tools.path_utils`): relative to the working
  directory, ``~`` expanded, macOS screenshot name variants tried, and no
  deny list (READ2).
- Loading is bounded: at most :data:`MAX_IMAGE_ATTACHMENTS_PER_TURN` images per
  turn, each at most :data:`MAX_IMAGE_ATTACHMENT_BYTES`, and at most
  :data:`MAX_TOTAL_IMAGE_ATTACHMENT_BYTES` in aggregate.
- Type validation is by magic bytes (not by extension): only PNG/JPEG/GIF/WebP
  are accepted. Arbitrary binary or non-image content fails closed.
- Failures fail closed with a short, safe reason label. One bad reference never
  blocks a good one and never injects unsafe content.
- Only safe metadata crosses the archive boundary via :meth:`safe_metadata`:
  counters plus each loaded image's media type, byte count, and sha256. The raw
  base64 image data lives only on :class:`ProviderImageAttachment` (carried in
  ``ProviderRequest`` and consumed by the adapter) and is never archived.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from pipy_harness.native.tools.path_utils import resolve_read_path

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pipy_harness.native.agent.content import ImageContent
    from pipy_harness.native.agent.messages import AgentMessage

MAX_IMAGE_ATTACHMENTS_PER_TURN: int = 4
MAX_IMAGE_ATTACHMENT_BYTES: int = 5 * 1024 * 1024
MAX_TOTAL_IMAGE_ATTACHMENT_BYTES: int = 16 * 1024 * 1024
_MAX_REFERENCE_PATH_LENGTH: int = 1024

SUPPORTED_IMAGE_MEDIA_TYPES: frozenset[str] = frozenset(
    {"image/png", "image/jpeg", "image/gif", "image/webp"}
)

# ``@image:`` (or ``@img:``) followed by a non-whitespace path, or a quoted
# ``@image:"path with spaces"`` so clipboard/dropped paths containing spaces
# resolve as a single token. Anchored to the start or to whitespace / opening
# punctuation so ordinary prose like ``me@image:host`` is never a reference.
_IMAGE_REFERENCE_PATTERN = re.compile(
    r"""(?:^|(?<=[\s(\[{"']))@(?:image|img):(?:"([^"]+)"|(\S+))"""
)
_TRAILING_PUNCTUATION = ").,;:!?]}\"'"

_LOADED_REASON = "loaded"
_INVALID_REASON = "invalid_reference"
_MISSING_REASON = "missing_file"
_NOT_FILE_REASON = "not_a_regular_file"
_OVERSIZED_REASON = "oversized_image"
_UNSUPPORTED_REASON = "unsupported_or_non_image_type"
_BUDGET_REASON = "attachment_budget_exhausted"
_READ_FAILED_REASON = "read_failed"


@dataclass(frozen=True, slots=True)
class ProviderImageAttachment:
    """One loaded, provider-visible image attachment.

    ``data_base64`` is the only field that carries raw image content; it lives
    in memory and travels through ``ProviderRequest`` to the adapter alone.
    :meth:`safe_metadata` deliberately excludes it so the archive boundary only
    ever sees the media type, byte count, and content hash.
    """

    media_type: str
    data_base64: str
    byte_count: int
    sha256: str
    source_label: str

    def safe_metadata(self) -> dict[str, object]:
        return {
            "media_type": self.media_type,
            "byte_count": self.byte_count,
            "sha256": self.sha256,
        }


@dataclass(frozen=True, slots=True)
class ResolvedImageAttachment:
    """One attempted ``@image:`` reference and its bounded outcome."""

    raw: str
    loaded: bool
    reason: str
    attachment: ProviderImageAttachment | None = None


@dataclass(frozen=True, slots=True)
class ImageAttachmentResolution:
    """Aggregate outcome of resolving every ``@image:`` reference in a prompt."""

    references: tuple[ResolvedImageAttachment, ...] = ()
    over_budget_count: int = 0

    @property
    def reference_count(self) -> int:
        return len(self.references) + self.over_budget_count

    @property
    def loaded_count(self) -> int:
        return sum(1 for reference in self.references if reference.loaded)

    @property
    def failed_count(self) -> int:
        return sum(1 for reference in self.references if not reference.loaded)

    @property
    def used(self) -> bool:
        return self.loaded_count > 0

    def attachments(self) -> tuple[ProviderImageAttachment, ...]:
        """Return the loaded provider-visible attachments (raw data included)."""

        return tuple(
            reference.attachment
            for reference in self.references
            if reference.loaded and reference.attachment is not None
        )

    def diagnostics(self) -> tuple[str, ...]:
        """Return safe local diagnostic lines for the user's error stream."""

        lines: list[str] = []
        for reference in self.references:
            if reference.loaded:
                continue
            lines.append(
                f"pipy: @image:{_display_label(reference.raw)} attachment "
                f"skipped: {reference.reason}."
            )
        if self.over_budget_count:
            lines.append(
                "pipy: additional @image references ignored: per-turn limit "
                f"({MAX_IMAGE_ATTACHMENTS_PER_TURN})."
            )
        return tuple(lines)

    def safe_metadata(self) -> dict[str, object]:
        """Return archive-safe metadata only (no raw image data).

        Counters plus, for each loaded image, its media type / byte count /
        sha256. The raw base64 payload is never included.
        """

        loaded = self.attachments()
        return {
            "image_attachment_count": self.reference_count,
            "image_attachment_loaded_count": self.loaded_count,
            "image_attachment_failed_count": self.failed_count,
            "image_attachment_over_budget_count": self.over_budget_count,
            "image_attachment_total_bytes": sum(a.byte_count for a in loaded),
            "image_attachment_media_types": [a.media_type for a in loaded],
            "image_attachment_sha256s": [a.sha256 for a in loaded],
        }


def detect_image_media_type(data: bytes) -> str | None:
    """Return the media type for ``data`` by magic bytes, or None if unknown."""

    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "image/gif"
    if len(data) >= 12 and data[0:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def parse_image_references(text: str) -> tuple[str, ...]:
    """Return ordered, de-duplicated ``@image:`` / ``@img:`` paths in ``text``."""

    seen: set[str] = set()
    ordered: list[str] = []
    for match in _IMAGE_REFERENCE_PATTERN.finditer(text):
        quoted, unquoted = match.group(1), match.group(2)
        # A quoted token delimits the path exactly (spaces allowed); only an
        # unquoted token trims trailing prose punctuation.
        token = quoted if quoted is not None else unquoted.rstrip(_TRAILING_PUNCTUATION)
        if not token or token in seen:
            continue
        seen.add(token)
        ordered.append(token)
    return tuple(ordered)


def resolve_image_attachments(
    text: str,
    *,
    workspace_root: Path,
    max_attachments: int = MAX_IMAGE_ATTACHMENTS_PER_TURN,
    max_attachment_bytes: int = MAX_IMAGE_ATTACHMENT_BYTES,
    max_total_bytes: int = MAX_TOTAL_IMAGE_ATTACHMENT_BYTES,
) -> ImageAttachmentResolution:
    """Resolve every ``@image:`` reference in ``text`` through the bounded loader."""

    tokens = parse_image_references(text)
    if not tokens:
        return ImageAttachmentResolution()

    workspace = workspace_root.expanduser().resolve()
    attempted = tokens[:max_attachments]
    over_budget = len(tokens) - len(attempted)

    references: list[ResolvedImageAttachment] = []
    loaded_bytes = 0
    for token in attempted:
        resolved = _resolve_one(
            token,
            workspace=workspace,
            max_attachment_bytes=max_attachment_bytes,
            max_total_bytes=max_total_bytes,
            loaded_bytes=loaded_bytes,
        )
        references.append(resolved)
        if resolved.loaded and resolved.attachment is not None:
            loaded_bytes += resolved.attachment.byte_count

    return ImageAttachmentResolution(
        references=tuple(references),
        over_budget_count=over_budget,
    )


def _prevalidate_candidate(
    token: str,
    *,
    workspace: Path,
    max_attachment_bytes: int,
    max_total_bytes: int,
    loaded_bytes: int,
) -> tuple[Path | None, str]:
    """Resolve and stat-check a reference token before any read.

    Returns ``(candidate, reason)``. On success ``candidate`` is the resolved
    file path and ``reason`` is ``_LOADED_REASON``; on any rejection
    ``candidate`` is ``None`` and ``reason`` is the specific rejection reason.
    The bounded descriptor read and authoritative size re-check stay in
    :func:`_resolve_one`.
    """

    if len(token) > _MAX_REFERENCE_PATH_LENGTH:
        return None, _INVALID_REASON
    try:
        candidate = resolve_read_path(token, workspace)
    except ValueError:
        return None, _INVALID_REASON
    if not candidate.exists():
        return None, _MISSING_REASON
    if not candidate.is_file():
        return None, _NOT_FILE_REASON
    try:
        size = candidate.stat().st_size
    except OSError:
        return None, _READ_FAILED_REASON
    if size > max_attachment_bytes:
        return None, _OVERSIZED_REASON
    if loaded_bytes + size > max_total_bytes:
        return None, _BUDGET_REASON
    return candidate, _LOADED_REASON


def _resolve_one(
    token: str,
    *,
    workspace: Path,
    max_attachment_bytes: int,
    max_total_bytes: int,
    loaded_bytes: int,
) -> ResolvedImageAttachment:
    candidate, reason = _prevalidate_candidate(
        token,
        workspace=workspace,
        max_attachment_bytes=max_attachment_bytes,
        max_total_bytes=max_total_bytes,
        loaded_bytes=loaded_bytes,
    )
    if candidate is None:
        return ResolvedImageAttachment(raw=token, loaded=False, reason=reason)
    try:
        # Nonblocking open prevents a replacement FIFO from hanging before fstat.
        descriptor = os.open(candidate, os.O_RDONLY | os.O_NONBLOCK)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                return ResolvedImageAttachment(
                    raw=token, loaded=False, reason=_NOT_FILE_REASON
                )
            stream = os.fdopen(descriptor, "rb", buffering=0)
            descriptor = -1  # stream now owns the descriptor
            with stream:
                budget = min(max_attachment_bytes, max_total_bytes - loaded_bytes)
                # A raw read may return short; loop so a partial read is never
                # mistaken for the whole image.
                chunks: list[bytes] = []
                remaining = budget + 1
                while remaining > 0:
                    chunk = stream.read(remaining)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    remaining -= len(chunk)
                data = b"".join(chunks)
        finally:
            if descriptor >= 0:
                os.close(descriptor)
    except OSError:
        return ResolvedImageAttachment(
            raw=token, loaded=False, reason=_READ_FAILED_REASON
        )
    # The extra byte detects growth without allocating beyond the I/O budget.
    if len(data) > max_attachment_bytes or loaded_bytes + len(data) > max_total_bytes:
        return ResolvedImageAttachment(
            raw=token, loaded=False, reason=_OVERSIZED_REASON
        )
    media_type = detect_image_media_type(data)
    if media_type is None or media_type not in SUPPORTED_IMAGE_MEDIA_TYPES:
        return ResolvedImageAttachment(
            raw=token, loaded=False, reason=_UNSUPPORTED_REASON
        )

    attachment = ProviderImageAttachment(
        media_type=media_type,
        data_base64=base64.b64encode(data).decode("ascii"),
        byte_count=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        source_label=_display_label(token),
    )
    return ResolvedImageAttachment(
        raw=token, loaded=True, reason=_LOADED_REASON, attachment=attachment
    )


class ImageBlocksRefused(ValueError):
    """Image blocks the ordinary limits refuse before admission (DE44n).

    ``reason`` is the ordinary loader's label for a limit, or ``None`` for a
    value that is no list of Pi ``ImageContent`` blocks.
    """

    def __init__(self, reason: str | None) -> None:
        super().__init__(reason or "invalid image blocks")
        self.reason = reason


def checked_image_blocks(
    value: object,
    *,
    max_attachments: int = MAX_IMAGE_ATTACHMENTS_PER_TURN,
    max_attachment_bytes: int = MAX_IMAGE_ATTACHMENT_BYTES,
    max_total_bytes: int = MAX_TOTAL_IMAGE_ATTACHMENT_BYTES,
) -> tuple[ImageContent, ...]:
    """Pi RPC ``images`` (``{"type": "image", "data", "mimeType"}`` blocks)
    under the limits an ``@image:`` reference meets: at most
    ``max_attachments`` images, each at most ``max_attachment_bytes`` and
    ``max_total_bytes`` together once decoded, and a PNG/JPEG/GIF/WebP whose
    magic bytes match its ``mimeType``. Where the ordinary loader skips a
    reference, an RPC input is refused whole (:class:`ImageBlocksRefused`).
    """
    from pipy_harness.native.agent.content import ImageContent

    decoded = _decoded_blocks(value, max_attachments, max_attachment_bytes)
    total = 0
    for _, mime_type, data in decoded:
        if len(data) > max_attachment_bytes:
            raise ImageBlocksRefused(_OVERSIZED_REASON)
        total += len(data)
        if total > max_total_bytes:
            raise ImageBlocksRefused(_BUDGET_REASON)
        detected = detect_image_media_type(data)
        if detected not in SUPPORTED_IMAGE_MEDIA_TYPES or detected != mime_type:
            raise ImageBlocksRefused(_UNSUPPORTED_REASON)
    return tuple(ImageContent(text, mime_type) for text, mime_type, _ in decoded)


def _decoded_blocks(
    value: object, max_attachments: int, max_attachment_bytes: int
) -> list[tuple[str, str, bytes]]:
    """Each block's base64 text, declared type and decoded bytes; the count
    and a text too long for ``max_attachment_bytes`` refuse before any
    decoding."""
    if value is None:
        return []
    if type(value) is not list:
        raise ImageBlocksRefused(None)
    if len(value) > max_attachments:
        raise ImageBlocksRefused(_BUDGET_REASON)
    decoded: list[tuple[str, str, bytes]] = []
    for block in value:
        if (
            type(block) is not dict
            or set(block) != {"type", "data", "mimeType"}
            or block["type"] != "image"
            or type(block["data"]) is not str
            or type(block["mimeType"]) is not str
        ):
            raise ImageBlocksRefused(None)
        if len(block["data"]) > 4 * (max_attachment_bytes // 3 + 1):
            raise ImageBlocksRefused(_OVERSIZED_REASON)
        try:
            data = base64.b64decode(block["data"], validate=True)
        except ValueError:
            raise ImageBlocksRefused(None) from None
        decoded.append((block["data"], block["mimeType"], data))
    return decoded


def image_block_attachments(
    images: tuple[ImageContent, ...],
) -> tuple[ProviderImageAttachment, ...]:
    """A user message's image blocks as the attachments an adapter sends."""
    attachments = []
    for index, image in enumerate(images, 1):
        try:
            data = base64.b64decode(image.data)
        except ValueError:
            data = b""
        attachments.append(
            ProviderImageAttachment(
                media_type=image.mime_type,
                data_base64=image.data,
                byte_count=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
                source_label=f"image {index}",
            )
        )
    return tuple(attachments)


def turn_image_attachments(
    history: Sequence[AgentMessage], run: Sequence[AgentMessage] = ()
) -> tuple[ProviderImageAttachment, ...]:
    """The attachments of a durable request's turn (DE44n): the images of
    the user messages that end ``history``, in order, within the ordinary
    per-turn budget (an image over it is skipped, as the ``@image:`` loader
    skips a reference). ``run`` is the run seed's messages: when its input
    is among them, the messages before it belong to an earlier run (one
    that failed leaves no answer in the history) and send nothing. The
    ordinary loop sends a turn's images with the turn's first request,
    riding on the latest user message; a tool round and a later turn send
    none."""
    from pipy_harness.native.agent.messages import AgentUserMessage

    trailing: list[AgentUserMessage] = []
    for message in reversed(tuple(history)):
        if type(message) is not AgentUserMessage:
            break
        trailing.insert(0, message)
    first = run[-1] if run else None
    if type(first) is AgentUserMessage and first in trailing:
        # The last equal message: an earlier run may have sent the same.
        trailing = trailing[len(trailing) - 1 - trailing[::-1].index(first) :]
    kept: list[ProviderImageAttachment] = []
    total = 0
    for message in trailing:
        for attachment in image_block_attachments(message.images):
            if (
                len(kept) < MAX_IMAGE_ATTACHMENTS_PER_TURN
                and total + attachment.byte_count <= MAX_TOTAL_IMAGE_ATTACHMENT_BYTES
            ):
                kept.append(attachment)
                total += attachment.byte_count
    return tuple(kept)


def _display_label(raw: str) -> str:
    """Return a terminal-safe rendering of a raw reference token."""

    cleaned = "".join(char for char in raw if ord(char) >= 32 and char != "\x7f")
    return cleaned or "<unprintable>"


__all__ = [
    "MAX_IMAGE_ATTACHMENTS_PER_TURN",
    "MAX_IMAGE_ATTACHMENT_BYTES",
    "MAX_TOTAL_IMAGE_ATTACHMENT_BYTES",
    "SUPPORTED_IMAGE_MEDIA_TYPES",
    "ImageAttachmentResolution",
    "ImageBlocksRefused",
    "ProviderImageAttachment",
    "ResolvedImageAttachment",
    "checked_image_blocks",
    "detect_image_media_type",
    "image_block_attachments",
    "parse_image_references",
    "resolve_image_attachments",
    "turn_image_attachments",
]
