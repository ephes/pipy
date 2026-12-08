# DE33 — built-in tools and image semantics

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
package `packages/durable`: code `src/tools/` (`read.ts`, `write.ts`,
`edit.ts`, `edit-diff.ts`, `bash.ts` with `createPowerShellTool`,
`file-mutation-queue.ts`, `path-utils.ts`, `env.ts`, `image.ts`,
`image-processor.ts`, `index.ts` with `createCodingTools`) and
`src/images/` (`index.ts` `createPhotonImages`, `exif.ts`, `node.ts`,
`node-worker.ts`, `cloudflare.ts`). Tests: `tools.test.ts`,
`tools-images.test.ts`, `tools-read-differential.test.ts`,
`images-wasm-module.test.ts`, and the tool parts of `harness-tools`,
`harness-tools-recovery` and `harness-read-only`.
Plan row
[DE33 / DE32](2026-10-19-durable-execution-plan.md#milestone-c-full-workflows-python-codemode-and-host-facilities),
parity rows P34 (built-in tools and images) and the tool-result half of
P15 (rich blocks: images in results), and bridge row U53 (`read` declares
text-or-image structured output). They stay OPEN until the pinned
comparison of DE33g closes them. Docs: [durable tools](../durable-tools.md)
and [durable coding tools](../durable-coding-tools.md).

Paths below are relative to `src/pipy_harness/native/durable/`.

## What Pi's durable coding tools are

Pi durable ships `read`, `write`, `edit`, `bash` and, on request,
`powershell` as one extension, `coding-tools`, that **nothing installs
automatically** (`createCodingTools(options)`). They differ from the coding
agent's tools (which pipy's `native/tools/` port, at pi-mono `a447ba11`):

1. **Every file and process operation goes through the call's
   `ExecutionEnv`** (`api.env`; a call without one fails with an ordinary
   error result). `read` opens a binary reader and uses its line scan, so it
   reads only one scan plus the head of a large file; the mutation queue
   keys a file by the environment's file-system id and canonical path;
   `bash` runs `env.exec` with the retained window and spill limits.
2. **Remarks are diagnostics, not text.** Truncation, continuation, image
   notes and exit codes are `ToolDiagnostic`s (`info`, `warn`, `error`, with
   codes such as `truncated`, `image`, `unsupported_image`, `exit_code`,
   `full_output`); the content is only file text, one image, or the shell's
   retained output.
3. **Structured output.** `read` returns the text or the image block
   (U53), `bash`/`powershell` `{output, truncated, fullOutputPath?,
   exitCode}`; `edit` details `{diff, patch, firstChangedLine?}`.
4. **Images.** Without a processor, `read` passes a supported inline image
   (PNG, JPEG, GIF, WebP) through as it is when its base64 fits
   `maxBytes` and its header dimensions fit the limits, and refuses
   anything else with an `unsupported_image` error result. With an
   `ImageProcessor` (Photon in Pi) it decodes, orients by EXIF, scales,
   re-encodes (PNG then JPEG 80/70/55/40, JPEG first for a JPEG) and
   shrinks by quarters until the base64 fits. The limits come from the
   conversation model (`inputLimits.images.resize`, default 2000x2000 and
   4.5 MiB of base64).
5. **Replay.** Every coding tool is `replay: "unsafe"` (Pi's default); no
   writing tool is marked safe.

## What main already has

- **Native coding-agent tools** (`native/tools/`): `read` (whole-file read,
  remarks in the text, `process_image` through Pillow), `write`, `edit`
  with `edit_diff.py` (coding-agent algorithm), `bash` with the durable
  bash guard (DE16i), `file_mutation_queue.py` keyed by `realpath`, and
  `image_mime.detect_supported_image_mime_type` (same rules as Pi's
  `detectSupportedImageMimeType`, on a 4100-byte head). The durable product
  binds them as its built-in catalog (`tool_execution.builtin_registrations`,
  implementation `pipy.native.<name>`, revision `1`, `unsafe`).
- **Optional Pillow** (`images` extra, `pillow>=12,<13`) behind
  `native/image_process.py` (coding-agent `processImage` port).
- **Registry tools** (DE24e1/e2): `executable_tool(ToolRegistration(port,
  implementation, revision, replay, output_limits))`, output limits on the
  stored projection (DE24e2a), structured output checks (DE24d), reported
  diagnostics and retained output (DE13b, P16 S1/S2), images and signed text
  in stored results (P15 S4).
- **DE32a**: the pure line scanner `env/line_scan.py` (`LineScan`).
- Not on main: the `ExecutionEnv` (DE32b, OPEN), any durable tool that
  reaches files through it, Pi's durable image rules, an `ImageProcessor`
  seam, per-tool live output windows.

## Slices

| Slice | Scope | Depends on | Status |
| --- | --- | --- | --- |
| DE33a | Image semantics without an environment: Pi `image.ts` (streamed detection over a byte source with the 64 KiB APNG chunk walk, header dimensions for PNG/GIF/WebP VP8/VP8L/VP8X/JPEG SOF), `image-processor.ts` (`ImageLimits`, `DEFAULT_IMAGE_LIMITS`, `PreparedImage`, the `ImageProcessor` protocol, inline types, base64 length), `exif.ts` (orientation of JPEG APP1 and WebP EXIF), an optional Pillow `ImageProcessor` with Pi's `createPhotonImages` algorithm, and `read`'s image result (`readImage`: pass-through, refusals, processor notes, the model-without-images note) as a native tool result with diagnostics; the result round-trips through a durable receipt. | main | Implemented |
| DE33b | Edit core without an environment: Pi `edit-diff.ts` at 1.5 against native `tools/edit_diff.py` (fuzzy match, overlap and uniqueness errors, BOM, CRLF, diff and unified patch, `firstChangedLine`), `prepareEditArguments` (JSON-string, single-object and top-level `oldText`/`newText` repair on a copy), `validateEditInput`, the edit and write result shapes and `EditToolDetails`. A differential test drives both implementations over Pi's `tools.test.ts` edit cases; differences are fixed in a durable module, never in the shared native one. | main | Open |
| DE33c | Durable `read` on the DE32b environment: path resolution (`resolveReadToolPath`: Unicode spaces, `@`, AM/PM narrow space, NFD, curly apostrophe), the binary reader with DE32a's scan (`readText`/`readHead`, Pi `tools-read-differential`: exactly what decoding the whole file gives, fractional and negative offsets/limits, the BOM), the `truncated` diagnostics (`info`; `warn` with the `sed` hint for a first line over the byte limit), offset past the end, a growing log, the image branch of DE33a with the reread-once rule (`changed while it was read`), the model's image input from the call's agent, U53 `structuredOutputSchema`, `requireEnv`. | DE32b, DE33a | Open |
| DE33d | Durable `write` and `edit` on the environment with Pi's mutation queue: key = file-system id + canonical path (a missing file: canonical parent + name), shared across environment objects of one file system, never across file systems; the slot taken before awaiting; aborted calls keep the slot until they settle; symlinks; BOM/CRLF kept; DE33b's edit core. Restart: both `unsafe`; SIGKILL after the intent and after the file write but before the receipt settles `interrupted` without a second write, the file holds the whole old or whole new content (the environment's write), and the queue is process-local (empty after reopen). | DE32b, DE33b | Open |
| DE33e | Durable `bash` and `powershell` on `env.exec`: `commandPrefix`, `prepare(execution, api)`, timeout validation (finite, positive, at most 2147483.647 s), the program fallback on `spawn_error` (`pwsh`, then `powershell`, UTF-8 output prelude, one argv), streaming to the retained output with the window passed to the environment and its skipped counts, spill and the `full_output` diagnostic, `exit_code` error result, timeout and abort as thrown errors that keep the output, structured output. The DE16i guard (close stops the process group, SIGKILL takeover refusal) carries over to `env.exec`. | DE32b, DE33a | Open |
| DE33f | Per-tool live output windows: the retained window while a tool runs follows the registration's `outputLimits` (Pi's default keeps the head, `bash`/`powershell` declare `tail`), Pi's `truncated` diagnostic replaces native's `[tool output truncated]` notice for the durable coding tools, and the declared raw differences of `retained-tool-reporting-v1` that name DE33 are removed. | DE33e | Open |
| DE33g | The extension and the comparison: `create_coding_tools(images=None)` (`coding-tools`, implementations `pi.coding.<tool>`, declaration-digest revisions, all `unsafe`), `create_powershell_tool`, installation through an agent registry (DE24e1) and a product catalog (DE24e2b), recovery under a changed revision; the pinned reference phase `coding-tools-v1` (Pi's tools and native over the same fake environment and image fixtures); tool and image docs; P34, U53 and the P15 image cell. | DE33c–f | Open |

Order: a and b can run now (no environment). c, d and e need DE32b and
can run in parallel after it; f follows e; g closes DE33. Each slice is
sized for about one worker run; DE33c may split the text read (c1) from
the image branch and path variants (c2) if review grows it.

### Items earlier slices deferred to DE33

| Deferred item | From | Slice |
| --- | --- | --- |
| Pi's head-keeping live window against native's tail-keeping one (both hosts) | P16 S1/S2, [tool details](../tool-details.md), [loop integration design](../durable-loop-integration-design.md) | DE33f |
| Pi's `truncated` diagnostic against native's `[tool output truncated]` | DE24d, DE24e2a, `retained-tool-reporting-v1` | DE33f (coding tools); other tools keep the native notice |
| The reported-output window while a tool runs keeps the native bound (DE24e2a "not adapted") | DE24e2a | DE33f |
| `read` declares text-or-image structured output (U53) | [release 1.5 bridge](2026-11-03-durable-release-1.5-bridge.md) | DE33c (schema), DE33a (image block value) |
| Images in recovered tool results (P15 image cell, "recovered attachment fidelity") | P15, plan row | DE33a (receipt round trip), DE33g (comparison) |
| Code Mode `image()` over `read`'s structured image | U53 | Stays DE37/DE38; DE33c provides the value |
| Per-conversation environments | DE32b, DE31h | Stays DE31h/DE32b; DE33 tools read `api.env` only |

### Overlaps

| Area | Other milestone | Who takes what |
| --- | --- | --- |
| Execution environment | DE32b (OPEN) | DE32b owns `env/` except `line_scan.py` (DE32a) and every adapter. DE33 never adds an environment method; DE33c–e use what DE32b defines. DE33a and DE33b use no environment at all. |
| Native coding-agent tools | ordinary loop, durable product default | DE33 does not change `native/tools/` or `native/image_process.py`; it reads helpers from them (`image_mime`, `edit_diff`) only where Pi's durable rule is the same, pinned by a test. |
| Compaction | DE29 (in progress) | Not touched. |
| Subagents and handles | DE31 (in progress) | Not touched; a child conversation gets coding tools only through its agent, as any conversation. |
| Code Mode | DE35–DE38 | DE33 provides `read`'s structured output; `image()` and catalog globals stay with DE38. |
| Product, RPC, TUI | DE42, DE43 | No DE33 slice changes a product default. |

## Design decisions

Decided here without an owner question; a later slice that changes one
records why.

1. **A separate durable package, defaults unchanged.** The durable coding
   tools live in `coding_tools/` (a subpackage of `durable/`), as Pi keeps
   them in `tools/` beside the Harness. The native `read`, `write`, `edit`,
   `bash` stay the ordinary loop's tools and the durable product's
   built-in catalog. Switching the product's default catalog to the
   durable coding tools is a product decision for DE42/DE43 (Pi itself
   installs them nowhere automatically); DE33g only makes them
   installable.
2. **Pillow is the optional processor.** Photon (Rust/WASM) is not a
   Python dependency; the `images` extra already installs Pillow, and no
   new dependency is added. `coding_tools.pillow_images.pillow_images()`
   returns an `ImageProcessor`, or `None` when Pillow cannot be imported,
   so `create_coding_tools(images=pillow_images())` degrades to Pi's
   no-processor behaviour. It decodes only PNG, JPEG, GIF, WebP and BMP
   (what detection admits), refuses images over Pillow's
   `MAX_IMAGE_PIXELS` (Photon has no such limit) and uses Pillow's Lanczos
   filter; encoded bytes differ from Photon's, so tests compare MIME
   types, dimensions, decoded block colours, notes and byte bounds, never
   encoded bytes.
3. **Pi's algorithm, not the coding agent's.** The durable processor
   follows `images/index.ts`: decode first (a damaged file is an error
   even when it would pass through), pass through when inline, upright
   (EXIF 1) and within both dimensions and `base64Length <= maxBytes`;
   otherwise orient, scale with `min(1, maxW/w, maxH/h)` and JavaScript
   rounding (at least one pixel a side), try PNG then JPEG 80, 70, 55, 40
   (the JPEG qualities first for a JPEG source) and shrink by
   `floor(0.75)` until 1x1. `native/image_process.py` keeps the coding
   agent's (strict `<` limit, quality 85 first, different notes).
4. **EXIF from the bytes.** Orientation is Pi's `exifOrientation` port
   (first IFD of a JPEG APP1 or a WebP `EXIF` chunk, with or without the
   `Exif\0\0` prefix; 1 when absent or out of range), applied with
   Pillow's transposes; Pillow's own `exif_transpose` is not used, so the
   rule for which orientation counts is Pi's.
5. **Synchronous processor.** `ImageProcessor.prepare(data, mime_type,
   limits)` is synchronous: native tools run on a worker thread already.
   Pi's Node worker thread and idle timer (`createNodePhotonImages`) and
   the Cloudflare module have no native counterpart.
6. **The model's image limits.** Native models carry `input` but no
   `inputLimits`; `ImageModel.of(spec)` reads vision from `input` and
   uses `DEFAULT_IMAGE_LIMITS`; without a model it is Pi's "takes images
   within the defaults". A catalog field for per-model limits is a later
   catalog slice; the function takes the limits as a value, so it does not
   change.
7. **Diagnostics through the context.** Native results have no
   `diagnostics` field; a coding tool reports each diagnostic through
   `ToolContext.report_diagnostic` before it returns, which the durable
   projection renders in the `<harness>` block in order (DE13b). Pi's
   `warn` severity is native's `warning` (an existing declared spelling
   difference).
8. **Byte sources, not files.** DE33a's detection and image result take
   a byte source (`size` and `read(offset, length)`), Pi's `ByteSource`,
   so DE33c passes the DE32b binary reader unchanged; DE33a's tests use an
   in-memory source and a counting one.
9. **Replay stays unsafe.** No coding tool is marked replay-safe (plan
   row: "no general write marked safe"); `read` too, as in Pi. An
   interrupted call settles `interrupted` (DE13c1, DE24a) and is never
   re-run.
10. **Own modules, no pin raised.** `scheduler.py` and `session_core.py`
    are not changed by any DE33 slice; every new behaviour is in
    `coding_tools/`. DE33f's window change goes into the executor's
    window module, not the scheduler.

## DE33a acceptance

`tests/durable/test_coding_tools_images.py` (pure functions and the read
image result) and `tests/durable/test_coding_tools_image_receipt.py` (the
durable round trip), ported from Pi `tools-images.test.ts`; Pillow cases
are skipped when Pillow is missing, the others run without it:

- **Detection and dimensions** (`imageDimensions`, `detectSupportedImageMimeTypeOf`):
  PNG, JPEG (also after an APP0 and an EXIF APP1), GIF, WebP VP8, VP8L and
  VP8X headers give their sizes; a truncated JPEG gives none. The streamed
  detection equals the whole-buffer detection on the native fixtures, finds
  an `acTL` chunk far beyond the header, and never reads more than 64 KiB
  at once.
- **EXIF orientation**: big- and little-endian JPEG EXIF, after an APP0
  segment, 1 when absent or out of range; WebP EXIF chunks with and without
  the `Exif` prefix.
- **Without a processor** ("returns a supported image within the limits as
  it is", "refuses an image too large to send without reading it", "…wider
  or taller than the limits, by its header", "refuses a format that needs
  converting", "says when the model sees a placeholder", "applies the
  model's image limits"): the image block and the `Read image file [...]`
  info diagnostic, the exact refusal messages as `unsupported_image` error
  diagnostics with no output, the too-large refusal reading no more than
  the header and the chunk walk.
- **With the Pillow processor** ("passes an image that needs no change
  through untouched", "scales an image down … coordinates", "re-encodes a
  PNG too large for the byte limit as JPEG at its size, and shrinks it",
  "keeps at least one pixel on each side", "gives up when not even one
  pixel fits", "keeps a JPEG that must be re-encoded a JPEG", "converts a
  format providers do not take inline to PNG", "reports bytes it cannot
  decode as an error", every EXIF orientation 1–8 turned upright by block
  colours): Pi's notes word for word.
- **Durable round trip** (Memory and SQLite): a registry tool whose port
  returns the image result settles with the image block, the structured
  image value and the `image` info diagnostic in the `<harness>` block; an
  error result keeps its `unsupported_image` diagnostic and no image. A
  SQLite reopen projects the same result and the next provider request
  carries the same image. A SIGKILL cut right after the receipt's `COMMIT`
  (the hook blocks after the kill) leaves the settled result over two
  reopens, and the resumed run does not call the tool again.

Defaults unchanged: no product catalog, native tool or provider changes.

The fixture tool declares `READ_STRUCTURED_OUTPUT_SCHEMA` (Pi's
`readStructuredOutputSchema`, U53; the `read` tool takes it in DE33c), and
a calling tool reads the structured image value through a nested call,
which would be an `invalid_structured_output` error if the value broke
the schema (review round 1). The receipt cases run for a text-only model (the next request carries the
provider's placeholder and the tool's note says so) and a vision model
(the next request carries the image).

Without the change every case fails: the `coding_tools` package does not
exist (both files fail at import).

### DE33a decisions (2026-12-08)

11. **The tool reports, the projection renders.** `as_tool_result` gives
    an image result empty `output_text` and the image as its one block;
    the diagnostics go through `ToolContext.report_diagnostic`, so a
    stored result is the image followed by the `<harness>` text block,
    exactly as Pi's `appendToolResult` appends the rendered diagnostics.
12. **A placeholder is the provider's.** For a model without image input
    the tool still returns the image (Pi does too); the generation's
    existing `_for_model` replaces it with its placeholder in the request.
    The tool only adds Pi's note.

