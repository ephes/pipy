# Durable coding tools (DE33)

Pi durable 1.5.0 (pin `f9a26365`) ships `read`, `write`, `edit`, `bash`
and, on request, `powershell` as one opt-in extension, `coding-tools`,
that nothing installs automatically. They reach files and processes only
through the call's execution environment, report remarks as diagnostics
instead of text, and return structured output. pipy ports them in
`pipy_harness.native.durable.coding_tools`, slice by slice
([work order](specs/2026-12-08-durable-de33-slices.md)). The ordinary
`read`, `write`, `edit` and `bash` of `native/tools` stay the ordinary
loop's tools and the durable product's built-in catalog; nothing here
changes a default.

## Images (DE33a)

What `read` does with an image, without an environment yet (the `read`
tool itself is DE33c):

- **Detection** reads a byte source (`size`, `read(offset, length)`):
  the first 32 bytes, and for a PNG its chunk headers up to the first
  `acTL` (animated, so not an image) or `IDAT`, in blocks of at most
  64 KiB (`image.detect_supported_image_mime_type_of`). Supported are
  PNG, JPEG, GIF, WebP and BMP, as the ordinary `read` detects them.
- **Without a processor** an image passes through as it is when its
  format is inline (PNG, JPEG, GIF, WebP), its base64 fits the byte limit
  (checked from the file size before reading it) and the dimensions its
  header declares fit the pixel limits (`image.image_dimensions`).
  Anything else is an error result without output and with an
  `unsupported_image` error diagnostic, for example
  `a.bmp is an image (image/bmp) that needs converting, and no image
  processor is configured`.
- **With a processor** (`image_processor.ImageProcessor`) the image is
  prepared to fit; the optional one is `pillow_images.pillow_images()`,
  which needs Pillow (the `images` extra, no other dependency) and gives
  `None` without it. It decodes first (a damaged image is an error even
  when it would pass through), keeps an inline, upright image within the
  limits as it is, and otherwise turns it upright by its EXIF orientation
  (Pi's reading of the JPEG APP1 or WebP `EXIF` chunk), scales it to the
  pixel limits and encodes PNG, then JPEG at qualities 80, 70, 55 and 40
  (JPEG first for a JPEG), shrinking by a quarter until the base64 fits.
  BMP becomes PNG. Encoded bytes are Pillow's, not Photon's; Pillow does
  not decode images above its `MAX_IMAGE_PIXELS`.
- **The limits** are 2000x2000 pixels and 4.5 MiB of base64
  (`DEFAULT_IMAGE_LIMITS`). `read_image.ImageModel.of(spec)` reads whether
  the model takes images from its `input`; native models declare no
  per-model limits, so the defaults apply.
- **The result** (`read_image.read_image`) is one image block, also as
  the structured value `{"type": "image", "data", "mimeType"}`, and an
  `image` info diagnostic. `READ_STRUCTURED_OUTPUT_SCHEMA` is Pi's
  structured output schema for `read` (text, or this image object; bridge
  U53). The diagnostic reads `Read image file [image/png].`, followed by
  `Converted from image/bmp to image/png.`, `Resized from 4000x1000 to
  2000x500. Multiply coordinates by 2.00 to map them to the original.` or
  `The current model does not support images; it sees a placeholder
  instead.` as they apply. `read_image.as_tool_result` makes it a native
  tool result and reports the diagnostics through the tool context, so the
  durable projection shows them after the content:

  ```text
  <harness>
  [info (image)] Read image file [image/png].
  </harness>
  ```

  The stored result keeps the image across a reopen, the next provider
  request carries it (or the provider's placeholder for a model without
  image input), and a crash after the result committed does not run the
  tool again. Tests: `tests/durable/test_coding_tools_images.py`,
  `tests/durable/test_coding_tools_image_receipt.py`.

Not ported: Pi's Node worker thread and idle timer
(`createNodePhotonImages`) and the Cloudflare module; native tools run on
a worker thread already, so `prepare` is synchronous.
