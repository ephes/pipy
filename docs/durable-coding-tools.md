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

## Edit core (DE33b)

What `edit` and `write` do between reading and writing a file, without an
environment yet (the tools on the environment are [DE33d](#write-and-edit-de33d)):

- **Arguments** (`edit.prepare_edit_arguments`, Pi's `prepareArguments`):
  `edits` sent as a JSON string or as one edit object becomes a list, and a
  top-level `oldText`/`newText` pair is appended as the last edit, on a
  copy. The JSON is read as `JSON.parse` reads it: `NaN` and `Infinity`
  leave the string as it is (the ordinary `edit` would take them).
  `edit.validate_edit_input` refuses anything but a non-empty `edits` list
  with `Edit tool input is invalid. edits must contain at least one
  replacement.`
- **The edit** (`edit.edit_content(raw, edits, path)`): the BOM and the
  file's line ending (CRLF or LF) are kept; every edit is matched against
  the original (exactly, else after Pi's fuzzy normalization), must be
  unique and must not overlap; the error texts are Pi's. This is the same
  rule as the ordinary `edit` (`native/tools/edit_diff.py`), which the
  durable module reuses, pinned by a test against Pi durable's own module.
- **The result** is `Successfully replaced N block(s) in <path>.` with
  `EditToolDetails`: the display `diff`, `firstChangedLine` and the
  unified `patch` (new; jsdiff 8.0.4 `createTwoFilesPatch` with four lines
  of context and only the `---`/`+++` headers, as Pi writes it). `write`
  answers `Successfully wrote to <path>` without details.
- **A failed edit** (`edit.edit_error_result`) is an error result without
  output and with a `tool_error` error diagnostic, which is what Pi's
  Harness makes of the tool's thrown error:

  ```text
  <harness>
  [error (tool_error)] Found 5 occurrences of the text in a.txt. The text must be unique. Please provide more context to make it unique.
  </harness>
  ```

  The text and details keep across a reopen, and a crash after the result
  committed does not edit again. Tests:
  `tests/durable/test_coding_tools_edit.py` (the values of Pi durable's
  `edit-diff.ts` and `prepareEditArguments`, captured with
  `scripts/durable_reference/edit_core_capture.mts` into
  `tests/fixtures/durable/coding-edit-v1.expected.json`),
  `tests/durable/test_coding_tools_edit_receipt.py`.

## Write and edit (DE33d)

`coding_tools.file_tools` holds the tools themselves on the call's
execution environment (`create_write_tool()`, `create_edit_tool()`;
native tool ports with Pi's open schemas and descriptions). Nothing
installs them: the `coding-tools` extension and its registrations are
DE33g.

- **Through the environment only.** Each tool gets the environment with
  `require_env` and resolves the path as Pi's `resolveToolPath` does (one
  leading `@` dropped, Unicode spaces made spaces, then the environment's
  `absolute_path`). `write` writes the content (the environment creates
  missing parents and encodes lone surrogates as U+FFFD). `edit` checks
  that the path is a file or a symbolic link (`Could not edit file: <path>.
  Path is not a file.`), reads the text, applies the edit core above and
  writes the whole new text back, so a symbolic link stays a link and the
  BOM and line endings stay. An environment error of `edit` reads `Could
  not edit file: <path>. Error code: <code>.`; `write` shows the
  environment's message.
- **The mutation queue** (`coding_tools.mutation_queue`, Pi
  `file-mutation-queue.ts`): both tools run their mutation inside
  `with_file_mutation_queue(env, path, fn, cancel=...)`. The key is the
  environment's file-system `id` and the canonical path; a file that does
  not exist yet is keyed by its canonical parent joined with its name, so a
  `write` that creates a file through a symbolically linked directory and a
  later mutation through the real one wait for each other. Environment
  objects with the same `id` share keys, different ids never do. A call
  takes its slot before it waits, so calls run in the order their keys
  resolve. It is not a lock against `bash` or other processes.
- **Aborts.** The call's cancel event is Pi's abort signal. Each tool checks
  it when its turn in the queue comes, after the read and after the write,
  and answers `Operation aborted`. A call aborted before it starts meets the
  abort while it resolves its queue key and shows the environment's
  `aborted` message (the local one's is `aborted`), as Pi's does. Waiting for the slot does not watch the
  event: an aborted call keeps its slot until it settles, so a write that
  was already under way finishes before the next mutation of the file
  starts, and a call aborted while it waits gives up in its turn.
- **Failures are results.** Everything Pi's tools throw (no environment, an
  environment error, an edit that does not apply, an abort) is an error
  result without output and with a `tool_error` error diagnostic carrying
  Pi's message. The tool task then ends `completed`, where Pi's ends
  `failed`; the stored result is the same.
- **Restart.** Both tools are `unsafe` (Pi's default). A Session close or
  a SIGKILL after the call's intent committed settles the call
  `interrupted` on the next run without a second write. The file holds what
  the environment wrote: the old content when the cut came before the
  write, the new one when it came after. A kill inside one write of the
  local environment can leave a partial file, as Node's `writeFile` can;
  the tools add no atomic replace. The queue lives in the process only: a
  reopened Session or a new process starts with an empty queue.

Tests: `tests/durable/test_coding_tools_write_edit.py` (Pi `tools.test.ts`
"write" and "edit" on `LocalExecutionEnv`, with threads for Pi's
concurrent promises) and `tests/durable/test_coding_tools_write_edit_receipt.py`
(Memory and SQLite, reopen, a Session close while a write holds its slot,
SIGKILL before and after the write of both tools).
