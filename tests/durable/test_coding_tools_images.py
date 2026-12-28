"""DE33a: image semantics of the durable coding tools without an environment.

Ported from Pi durable 1.5.0 ``test/tools-images.test.ts`` (pin
``f9a26365``): ``src/tools/image.ts`` (detection over a byte source,
header dimensions), ``image-processor.ts`` (limits, base64 length),
``images/exif.ts``, ``images/index.ts`` (the processor, here on Pillow) and
``read.ts`` ``readImage`` (the image result). Encoded bytes of a processed
image are Pillow's, not Photon's: the cases compare MIME types, sizes,
decoded block colours, notes and byte bounds.
"""

from __future__ import annotations

import base64
from types import SimpleNamespace

import pytest
from coding_images_support import (
    CountingSource,
    blocks,
    bmp,
    decoded,
    gif,
    jpeg,
    jpeg_rgba,
    noisy_png,
    png,
    webp_with_orientation,
    with_orientation,
)

from pipy_harness.native.agent.content import ImageContent
from pipy_harness.native.durable.coding_tools.exif import exif_orientation
from pipy_harness.native.durable.coding_tools.image import (
    BytesSource,
    detect_supported_image_mime_type_of,
    image_dimensions,
)
from pipy_harness.native.durable.coding_tools.image_processor import (
    DEFAULT_IMAGE_LIMITS,
    INLINE_IMAGE_TYPES,
    ImageLimits,
    base64_length,
    to_base64,
)
from pipy_harness.native.durable.coding_tools.pillow_images import pillow_images
from pipy_harness.native.durable.coding_tools.read_image import (
    ImageModel,
    ReadResult,
    ToolDiagnostic,
    read_description_formats,
    read_image,
)
from pipy_harness.native.image_process import pillow_available
from pipy_harness.native.tools.image_mime import detect_supported_image_mime_type

needs_pillow = pytest.mark.skipif(not pillow_available(), reason="needs Pillow")


def read(name, data, *, images=None, input=("text", "image"), limits=None, source=None):
    """Pi's ``read`` helper: the image result of ``data`` for a model that
    takes ``input`` within ``limits``."""
    source = source or CountingSource(data)
    mime_type = detect_supported_image_mime_type_of(source)
    assert mime_type is not None
    model = ImageModel(
        None if "image" in input else "faux-1", limits or DEFAULT_IMAGE_LIMITS
    )
    return read_image(source, name, mime_type, images, model)


def messages(result):
    return [d.message for d in result.diagnostics]


def only_image(result):
    assert len(result.output) == 1
    (block,) = result.output
    assert isinstance(block, ImageContent)
    return block


def processor():
    found = pillow_images()
    assert found is not None
    return found


# Detection and dimensions (Pi ``imageDimensions``, ``detectSupportedImageMimeTypeOf``)


@needs_pillow
def test_reads_the_size_each_format_declares_in_its_header():
    assert image_dimensions(png(7, 5), "image/png") == (7, 5)
    assert image_dimensions(jpeg(7, 5), "image/jpeg") == (7, 5)
    assert image_dimensions(
        with_orientation(jpeg(7, 5), 6, app0=True), "image/jpeg"
    ) == (7, 5)
    assert image_dimensions(gif(300, 200), "image/gif") == (300, 200)

    def webp(kind, data):
        return (
            b"RIFF\x00\x00\x00\x00WEBP" + kind + b"\x00" * 4 + bytes(data) + bytes(16)
        )

    vp8 = webp(b"VP8 ", [0, 0, 0, 0x9D, 0x01, 0x2A, 0x2C, 0x01, 0xC8, 0x00])
    assert image_dimensions(vp8, "image/webp") == (300, 200)
    bits = 299 | (199 << 14)
    vp8l = webp(b"VP8L", [0x2F, *bits.to_bytes(4, "little")])
    assert image_dimensions(vp8l, "image/webp") == (300, 200)
    vp8x = webp(b"VP8X", [0, 0, 0, 0, 0x2B, 0x01, 0, 0xC7, 0, 0])
    assert image_dimensions(vp8x, "image/webp") == (300, 200)
    assert image_dimensions(b"\xff\xd8\xff", "image/jpeg") is None
    assert image_dimensions(png(7, 5), "image/bmp") is None


def test_streamed_detection_equals_the_whole_buffer_detection():
    samples = [
        png(3, 2),
        gif(),
        bmp(2, 2),
        webp_with_orientation(1, False),
        b"\xff\xd8\xff\xe0" + bytes(40),
        b"\xff\xd8\xff\xf7" + bytes(40),
        b"plain text\n",
        b"",
        png(3, 2)[:20],
    ]
    for data in samples:
        assert detect_supported_image_mime_type_of(
            BytesSource(data)
        ) == detect_supported_image_mime_type(data)


def test_detects_an_animated_png_whose_actl_chunk_lies_far_beyond_the_header():
    import struct
    import zlib

    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    still = png(2, 2)
    head, rest = still[:33], still[33:]
    filler = chunk(b"tEXt", b"k\x00" + b"x" * 200_000)
    animated = head + filler + chunk(b"acTL", bytes(8)) + rest
    plain = head + filler + rest
    source = CountingSource(animated)
    assert detect_supported_image_mime_type_of(source) is None
    assert source.largest <= 64 * 1024
    assert detect_supported_image_mime_type_of(CountingSource(plain)) == "image/png"


def test_base64_helpers_match_the_standard_encoding():
    for length in (0, 1, 2, 3, 4, 5, 8191, 8192, 8193, 10_000, 16_385):
        data = bytes((i * 37) % 256 for i in range(length))
        assert to_base64(data) == base64.b64encode(data).decode("ascii")
        assert base64_length(length) == len(to_base64(data))
    assert DEFAULT_IMAGE_LIMITS == ImageLimits(2000, 2000, int(4.5 * 1024 * 1024))
    assert INLINE_IMAGE_TYPES == {"image/png", "image/jpeg", "image/gif", "image/webp"}


# EXIF orientation (Pi ``exifOrientation``)


@needs_pillow
def test_reads_jpeg_exif_in_either_byte_order_after_app0_and_1_otherwise():
    plain = jpeg(2, 2)
    assert exif_orientation(with_orientation(plain, 6)) == 6
    assert exif_orientation(with_orientation(plain, 8, little=True)) == 8
    assert exif_orientation(with_orientation(plain, 5, app0=True)) == 5
    assert exif_orientation(with_orientation(plain, 9)) == 1
    assert exif_orientation(plain) == 1
    assert exif_orientation(png(2, 2)) == 1


def test_reads_webp_exif_chunks_with_and_without_the_exif_prefix():
    assert exif_orientation(webp_with_orientation(6, False)) == 6
    assert exif_orientation(webp_with_orientation(3, True)) == 3
    assert exif_orientation(b"") == 1
    assert exif_orientation(b"\xff\xd8") == 1


# read of images, without an image processor


def test_returns_a_supported_image_within_the_limits_as_it_is():
    data = png(8, 6)
    result = read("a.png", data)
    assert result == ReadResult(
        output=(ImageContent(to_base64(data), "image/png"),),
        structured={"type": "image", "data": to_base64(data), "mimeType": "image/png"},
        diagnostics=(
            ToolDiagnostic("info", "Read image file a.png [image/png].", code="image"),
        ),
    )
    tiny = only_image(read("a.gif", gif()))
    assert tiny == ImageContent(to_base64(gif()), "image/gif")


def test_refuses_an_image_too_large_to_send_without_reading_it():
    source = CountingSource(noisy_png(1100, 1100))
    result = read("big.png", None, source=source)
    assert result.output == () and result.is_error
    assert result.structured is None
    (diagnostic,) = result.diagnostics
    assert diagnostic.severity == "error" and diagnostic.code == "unsupported_image"
    assert diagnostic.message.startswith("big.png is an image (image/png) of ")
    assert diagnostic.message.endswith(
        ", too large to send, and no image processor is configured to shrink it"
    )
    # Only the header and the chunk walk, in blocks of at most 64 KiB.
    assert source.largest <= 64 * 1024


def test_refuses_an_image_wider_or_taller_than_the_limits_by_its_header():
    wide = read("wide.png", png(2001, 2))
    assert wide.output == () and wide.is_error
    assert messages(wide) == [
        "wide.png is an image (image/png) of 2001x2, larger than 2000x2000, "
        "and no image processor is configured to shrink it"
    ]
    tall = read("tall.gif", gif(1, 3000))
    assert messages(tall)[0].startswith(
        "tall.gif is an image (image/gif) of 1x3000, larger than 2000x2000"
    )


def test_refuses_an_image_whose_size_cannot_be_read():
    broken = gif()[:9]
    result = read_image(BytesSource(broken), "b.gif", "image/gif", None, ImageModel())
    assert messages(result) == [
        "b.gif is an image (image/gif) whose size cannot be read"
    ]


def test_refuses_a_format_that_needs_converting():
    result = read("a.bmp", bmp(4, 4))
    assert result.output == () and result.is_error
    assert messages(result) == [
        "a.bmp is an image (image/bmp) that needs converting, "
        "and no image processor is configured"
    ]


def test_names_a_model_without_image_input_in_the_details_only():
    """Pi "keeps the model's lack of image input out of the result text": the
    text would stay wrong after a switch to a model that takes images."""
    result = read("a.png", png(4, 4), input=("text",))
    assert len(result.output) == 1
    assert messages(result) == ["Read image file a.png [image/png]."]
    assert result.details == {"imageUnsupportedByModel": "faux-1"}
    assert read("a.png", png(4, 4)).details is None


def test_the_image_model_of_a_native_model():
    assert ImageModel.of(None) == ImageModel(None, DEFAULT_IMAGE_LIMITS)
    text_only = SimpleNamespace(input=("text",), model_id="m")
    assert ImageModel.of(text_only) == ImageModel("m", DEFAULT_IMAGE_LIMITS)
    vision = SimpleNamespace(input=("text", "image"), model_id="m")
    assert ImageModel.of(vision).unsupported_by is None


@needs_pillow
def test_applies_the_model_s_image_limits_instead_of_the_defaults():
    data = png(8, 6)
    narrow = ImageLimits(4, 2000, DEFAULT_IMAGE_LIMITS.max_bytes)
    refused = read("a.png", data, limits=narrow)
    assert "of 8x6, larger than 4x2000," in messages(refused)[0]
    resized = read("a.png", data, limits=narrow, images=processor())
    width, height, _ = decoded(only_image(resized).data)
    assert (width, height) == (4, 3)


def test_lists_bmp_in_the_description_only_with_a_processor():
    assert read_description_formats(None) == "jpg, png, gif, webp"
    assert read_description_formats(object()) == "jpg, png, gif, webp, bmp"


# read of images, with the Pillow image processor


@needs_pillow
def test_passes_an_image_that_needs_no_change_through_untouched():
    data = png(8, 6)
    result = read("a.png", data, images=processor())
    assert result.output == (ImageContent(to_base64(data), "image/png"),)
    assert messages(result) == ["Read image file a.png [image/png]."]
    assert only_image(read("a.gif", gif(), images=processor())).mime_type == "image/gif"


@needs_pillow
def test_scales_an_image_down_and_says_how_to_map_coordinates_back():
    result = read("wide.png", png(4000, 1000), images=processor())
    block = only_image(result)
    assert decoded(block.data)[:2] == (2000, 500)
    assert messages(result) == [
        f"Read image file wide.png [{block.mime_type}]. Resized from 4000x1000 to 2000x500. "
        "Multiply coordinates by 2.00 to map them to the original."
    ]


@needs_pillow
def test_reencodes_a_png_too_large_as_jpeg_and_shrinks_it_when_that_is_not_enough():
    result = read("big.png", noisy_png(1100, 1100), images=processor())
    block = only_image(result)
    assert block.mime_type == "image/jpeg"
    assert messages(result) == [
        "Read image file big.png [image/jpeg]. Converted from image/png to image/jpeg."
    ]
    assert len(block.data) <= DEFAULT_IMAGE_LIMITS.max_bytes
    assert decoded(block.data)[:2] == (1100, 1100)
    tight = ImageLimits(2000, 2000, 200_000)
    shrunk = processor().prepare(noisy_png(2000, 2000), "image/png", tight)
    assert shrunk is not None and len(shrunk.data) <= tight.max_bytes
    assert shrunk.resized is not None
    assert shrunk.resized.from_size == (2000, 2000)
    assert shrunk.resized.to_size[0] < 2000


@needs_pillow
def test_keeps_at_least_one_pixel_on_each_side_of_an_extreme_aspect_ratio():
    result = processor().prepare(png(6000, 2), "image/png", DEFAULT_IMAGE_LIMITS)
    assert result is not None and result.resized is not None
    assert (result.resized.from_size, result.resized.to_size) == ((6000, 2), (2000, 1))


@needs_pillow
def test_gives_up_when_not_even_one_pixel_fits_the_byte_limit():
    limits = ImageLimits(2000, 2000, 8)
    assert processor().prepare(png(4, 4), "image/png", limits) is None


@needs_pillow
def test_keeps_a_jpeg_that_must_be_reencoded_a_jpeg():
    result = processor().prepare(
        with_orientation(jpeg(40, 30), 3), "image/jpeg", DEFAULT_IMAGE_LIMITS
    )
    assert result is not None and result.mime_type == "image/jpeg"
    assert result.converted_from is None and result.resized is None


@needs_pillow
def test_converts_a_format_providers_do_not_take_inline_to_png():
    result = read("a.bmp", bmp(4, 4), images=processor())
    assert only_image(result).mime_type == "image/png"
    assert messages(result) == [
        "Read image file a.bmp [image/png]. Converted from image/bmp to image/png."
    ]


@needs_pillow
def test_reports_bytes_it_cannot_decode_as_an_error():
    broken = png(4, 4)[:40]
    result = read("broken.png", broken, images=processor())
    assert result.output == () and result.is_error
    assert messages(result) == [
        "broken.png is an image (image/png) that cannot be prepared for the model"
    ]
    assert result.diagnostics[0].code == "unsupported_image"


@needs_pillow
def test_a_damaged_image_is_an_error_even_when_it_would_pass_through():
    # Decoded first, as Pi does: a cut-off PNG within every limit is refused.
    whole = png(8, 6)
    start = whole.index(b"IDAT") + 4
    # The compressed pixel data is garbage; the header still reads 8x6.
    damaged = whole[:start] + bytes(b ^ 0xFF for b in whole[start : start + 12])
    damaged += whole[start + 12 :]
    assert read("d.png", damaged).output  # passes through without a processor
    assert processor().prepare(whole, "image/png", DEFAULT_IMAGE_LIMITS) is not None
    assert processor().prepare(damaged, "image/png", DEFAULT_IMAGE_LIMITS) is None


def test_without_pillow_there_is_no_processor(monkeypatch):
    import builtins

    real = builtins.__import__

    def refuse(name, *args, **kwargs):
        if name == "PIL" or name.startswith("PIL."):
            raise ImportError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", refuse)
    assert pillow_images() is None


R, G, B = (255, 0, 0), (0, 255, 0), (0, 0, 255)
W, K, Y = (255, 255, 255), (0, 0, 0), (255, 255, 0)
STORED = [[R, G, B], [W, K, Y]]


def _mirror(grid):
    return [list(reversed(row)) for row in grid]


def _turn(grid):
    # A quarter turn clockwise: the left column, bottom to top, is the top row.
    return [[row[x] for row in reversed(grid)] for x in range(len(grid[0]))]


UPRIGHT = {
    1: STORED,
    2: _mirror(STORED),
    3: _turn(_turn(STORED)),
    4: _turn(_turn(_mirror(STORED))),
    5: _turn(_turn(_turn(_mirror(STORED)))),
    6: _turn(STORED),
    7: _turn(_mirror(STORED)),
    8: _turn(_turn(_turn(STORED))),
}


@needs_pillow
@pytest.mark.parametrize("orientation", range(1, 9))
def test_turns_each_exif_orientation_upright(orientation):
    rgba, width, height = blocks(STORED, 16)
    data = with_orientation(jpeg_rgba(rgba, width, height), orientation)
    prepared = processor().prepare(data, "image/jpeg", DEFAULT_IMAGE_LIMITS)
    assert prepared is not None
    seen_width, seen_height, pixels = decoded(prepared.data)
    expected = UPRIGHT[orientation]
    assert (seen_width, seen_height) == (len(expected[0]) * 16, len(expected) * 16)
    seen = [
        [
            tuple(
                255 if channel > 127 else 0
                for channel in pixels[
                    ((by * 16 + 8) * seen_width + bx * 16 + 8) * 4 : (
                        (by * 16 + 8) * seen_width + bx * 16 + 8
                    )
                    * 4
                    + 3
                ]
            )
            for bx in range(len(row))
        ]
        for by, row in enumerate(expected)
    ]
    assert seen == expected
