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
- Not on main when this order was written: the `ExecutionEnv` (DE32b,
  OPEN; b1–b3 have landed since), any durable tool that reaches files
  through it, Pi's durable image rules, an `ImageProcessor` seam, per-tool
  live output windows.

## Slices

| Slice | Scope | Depends on | Status |
| --- | --- | --- | --- |
| DE33a | Image semantics without an environment: Pi `image.ts` (streamed detection over a byte source with the 64 KiB APNG chunk walk, header dimensions for PNG/GIF/WebP VP8/VP8L/VP8X/JPEG SOF), `image-processor.ts` (`ImageLimits`, `DEFAULT_IMAGE_LIMITS`, `PreparedImage`, the `ImageProcessor` protocol, inline types, base64 length), `exif.ts` (orientation of JPEG APP1 and WebP EXIF), an optional Pillow `ImageProcessor` with Pi's `createPhotonImages` algorithm, and `read`'s image result (`readImage`: pass-through, refusals, processor notes, the model-without-images note) as a native tool result with diagnostics; the result round-trips through a durable receipt. | main | Implemented |
| DE33b | Edit core without an environment: Pi `edit-diff.ts` at 1.5 against native `tools/edit_diff.py` (fuzzy match, overlap and uniqueness errors, BOM, CRLF, diff and unified patch, `firstChangedLine`), `prepareEditArguments` (JSON-string, single-object and top-level `oldText`/`newText` repair on a copy), `validateEditInput`, the edit and write result shapes and `EditToolDetails`. A differential test drives both implementations over Pi's `tools.test.ts` edit cases; differences are fixed in a durable module, never in the shared native one. | main | Implemented |
| DE33c | Durable `read` on the DE32b environment: path resolution (`resolveReadToolPath`: Unicode spaces, `@`, AM/PM narrow space, NFD, curly apostrophe), the binary reader with DE32a's scan (`readText`/`readHead`, Pi `tools-read-differential`: exactly what decoding the whole file gives, fractional and negative offsets/limits, the BOM), the `truncated` diagnostics (`info`; `warn` with the `sed` hint for a first line over the byte limit), offset past the end, a growing log, the image branch of DE33a with the reread-once rule (`changed while it was read`), the model's image input from the call's agent, U53 `structuredOutputSchema`, `requireEnv`. | DE32b, DE33a | Implemented |
| DE33d | Durable `write` and `edit` on the environment with Pi's mutation queue: key = file-system id + canonical path (a missing file: canonical parent + name), shared across environment objects of one file system, never across file systems; the slot taken before awaiting; aborted calls keep the slot until they settle; symlinks; BOM/CRLF kept; DE33b's edit core. Restart: both `unsafe`; SIGKILL after the intent and after the file write but before the receipt settles `interrupted` without a second write, the file holds the whole old or whole new content (the environment's write), and the queue is process-local (empty after reopen). | DE32b, DE33b | Implemented |
| DE33e | Durable `bash` and `powershell` on `env.exec`: `commandPrefix`, `prepare(execution, api)`, timeout validation (finite, positive, at most 2147483.647 s), the program fallback on `spawn_error` (`pwsh`, then `powershell`, UTF-8 output prelude, one argv), streaming to the retained output with the window passed to the environment and its skipped counts, spill and the `full_output` diagnostic, `exit_code` error result, timeout and abort as thrown errors that keep the output, structured output. The DE16i guard (close stops the process group, SIGKILL takeover refusal) carries over to `env.exec`. | DE32b, DE33a | Implemented |
| DE33f | Per-tool live output windows: the retained window while a tool runs follows the registration's `outputLimits` (Pi's default keeps the head, `bash`/`powershell` declare `tail`), Pi's `truncated` diagnostic replaces native's `[tool output truncated]` notice for the durable coding tools, and the declared raw differences of `retained-tool-reporting-v1` that name DE33 are removed. | DE33e | Implemented |
| DE33g | The extension and the comparison: `create_coding_tools(images=None)` (`coding-tools`, implementations `pi.coding.<tool>`, declaration-digest revisions, all `unsafe`), `create_powershell_tool`, installation through an agent registry (DE24e1) and a product catalog (DE24e2b), recovery under a changed revision; the pinned reference phase `coding-tools-v1` (Pi's tools and native over the same fake environment and image fixtures); tool and image docs; P34, U53 and the P15 image cell. | DE33c–f | Implemented |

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

## DE33b acceptance

`tests/durable/test_coding_tools_edit.py` and
`tests/durable/test_coding_tools_edit_receipt.py`:

- **Pi's values, captured.** `scripts/durable_reference/edit_core_cases.py`
  lists the cases: Pi `tools.test.ts`'s edit cases (disjoint edits and both
  diff formats, overlap, missing and duplicate text, the two edits of the
  aborted-write case, the symlinked file's content, BOM and CRLF), the
  edit-diff rules those do not reach (fuzzy quotes, dashes, spaces and
  trailing whitespace with unchanged lines kept byte for byte, CRLF in the
  file and in `oldText`, old Mac endings, no final newline, emptying a
  file, inserting at the start, hunks apart and merged, astral characters,
  a whitespace-only `oldText`, the empty-`oldText`, no-change, not-found and
  duplicate errors of one and of several edits, a path with spaces) and 48
  seeded random edits; `generateUnifiedPatch` directly (empty sides, no
  change, CRLF lines, the final newline added and missing, context 0 and
  1); and 17 `prepareEditArguments` inputs.
  `scripts/durable_reference/edit_core_capture.mts` runs Pi durable 1.5.0's
  `edit-diff.ts` (with jsdiff 8.0.4, the lockfile's version, checked) and
  the `prepareEditArguments` cut out of `edit.ts` over them under Node; the
  output is `tests/fixtures/durable/coding-edit-v1.expected.json`. The
  durable module gives every value exactly, and leaves its argument input
  unchanged.
- **Native agrees where the rule is the same.** The native core
  (`native/tools/edit_diff.py`, as `EditTool` runs it) gives the same
  content, errors, display diff and `firstChangedLine` for every case, so
  the durable module reuses it; the patch is durable-only. Native's
  argument repair differs on exactly one captured input, `"[NaN]"`, which
  the durable module reads as `JSON.parse` does (also `-Infinity` and JSON
  nested too deep for Python, which stays a string).
- **Durable round trip** (Memory and SQLite): a registry tool on the core
  (it reads and writes the file itself) whose model arguments
  `prepare_edit_arguments` repairs settles with Pi's text and
  `EditToolDetails` and writes BOM and CRLF back; a duplicate match and an
  empty `edits` settle as error results with the `tool_error` diagnostic and
  leave the file as it was; a SQLite reopen projects the same result; a
  SIGKILL right after the result's `COMMIT` (the hook blocks after the kill)
  leaves the settled result over two reopens, the file edited once, and the
  resumed run does not call the tool again.

Without the change both files fail at import (no `coding_tools.edit`).
Review (Opus 5.5, high, baseline `6e2d50fb`): round 1 clean.
Defaults unchanged: no product catalog, native tool or provider changes.

### DE33b decisions (2026-12-08)

13. **Reuse the native core, pinned.** Pi durable's `edit-diff.ts` equals
    the coding agent's except for `generateUnifiedPatch`, so
    `coding_tools/edit_diff.py` re-exports `native/tools/edit_diff.py` and
    adds only the patch (jsdiff `structuredPatch` and `formatPatch` over the
    native `diffLines` port). The differential test is the pin: a native
    change that breaks Pi durable's values fails it.
14. **A failed edit is returned, not thrown.** Pi throws and its Harness
    stores an error result without output with a `tool_error` diagnostic;
    native turns a thrown port error into a fixed cause without its text,
    so `edit_error_result` returns that result and reports the diagnostic
    through the tool context. Pi's thrown error also ends the tool task
    `failed` (`Tool edit threw`), a returned error result ends it
    `completed`; whether the durable tools need that ending (a dedicated
    exception the executor maps) is DE33d's question, decided with the
    environment errors that throw the same way.
15. **Strict JSON in the repair.** `prepare_edit_arguments` refuses
    `NaN`/`Infinity` and treats Python's `RecursionError` as a parse
    failure. For nesting V8 parses but Python cannot, the string stays and
    the schema refuses it, where Pi's schema refuses the nested arrays:
    both an argument error.
16. **No schema or description yet.** `editSchema` (open objects) and the
    descriptions are declarations: they come with the tools in DE33d/DE33g.
    The receipt fixture declares the same shape itself.
17. **The capture is a test fixture, not a reference phase.** The capture
    script runs on a pinned checkout by hand; DE33g's `coding-tools-v1`
    phase makes the whole tool comparison a reference phase with manifest.
    Text encoding of the edited content (lone surrogates, which Node writes
    as U+FFFD) belongs to the environment's write (DE33d).

## DE33c acceptance

`tests/durable/test_coding_tools_read.py` (the tool's function and port)
and `tests/durable/test_coding_tools_read_receipt.py` (the durable tool on
the call's environment, Memory and SQLite):

- **Pi's values, captured.** `scripts/durable_reference/read_text_capture.mts`
  runs Pi durable 1.5.0's own `createReadTool()` on a `NodeExecutionEnv`
  over the cases of `tools-read-differential.test.ts` (400 seeded random
  files with BOMs, invalid and split UTF-8, CRLF, astral characters, files
  over the line and byte limits and one huge line; four offset/limit pairs
  each from `[undefined, 0, 1, 2, 3, 2.5, -4, 50, 2001, 3000, 1e20, NaN]`
  and `[undefined, 0, 1, 2, -3, -1e20, 1.5, 7, 2000, 2500, 1e20, NaN]`);
  the output is `tests/fixtures/durable/coding-read-v1.expected.json`
  (the shown text by SHA-256 and UTF-8 size, the rest literally). The
  durable `read_file` gives every one of the 1600 values exactly: the
  error message, the text, whether the structured output is that text, the
  details and the diagnostics. The same cases also run against a Python
  port of Pi's whole-file `referenceRead` (JavaScript `slice` semantics),
  as Pi's test does, and must reach every branch (error, `info` and `warn`
  truncation, continuation).
- **Pi's `tools.test.ts` read cases**: continuation as a diagnostic without
  code, truncation by line count with `details.truncation` (no `content`),
  no truncation for 2000 lines plus a trailing newline, the first line over
  the byte limit (`é` x 40000: 25600 characters shown and the `warn` with
  the `sed` hint), an offset past the end, a log that grows on every read
  (the scanned lines stay), an image by content, no environment; and the
  animated PNG whose `acTL` lies 200 kB beyond the header (text, as Pi).
- **Bounded reads**: a 20 MB file read from line 1000 reads at most 128 KiB
  as bytes besides the scan.
- **Reread once**: an image or text whose size or mtime changed between the
  two `info` calls is read again, and `<path> changed while it was read`
  after the second change; a grown text file is not reread.
- **Paths** (`resolveReadToolPath`): Unicode spaces, a leading `@`, then the
  variants in Pi's order (narrow no-break space before `AM.`/`PM.` in any
  case, NFD, curly apostrophe, NFD with curly apostrophe), the first that
  exists wins, else the plain resolved path, each variant asked once.
- **The tool**: Pi's schema (`foreign`: `offset`/`limit` are numbers), Pi's
  description (BMP only with a processor), `READ_STRUCTURED_OUTPUT_SCHEMA`;
  a thrown error (offset, missing file, no environment) is an error result
  without output and with a `tool_error` diagnostic; after cancellation the
  error propagates.
- **Durable** (Memory and SQLite): the stored text result with the
  rendered `truncated` diagnostic and its details, the continuation note,
  the error results (also for an offset of `2.5e20`, shown as JavaScript
  prints it) with the call ending `completed`; the image note follows the
  agent's model resolved through `models` (text-only: the placeholder note
  and the provider's placeholder; vision: the image; an agent without a
  model: no lookup, images within the defaults); a nested call gets the
  text as structured output within the declared schema; a SQLite reopen
  projects the same result; a SIGKILL inside the tool's first read through
  the environment leaves the same running call over two reopens, and the
  resumed run settles the `unsafe` call `interrupted` without reading again.

Without the change both files fail at import (no `coding_tools.read`).
Review (Opus 5.5, high, baseline `94010bb5`): round 1 suggestions only
(an unused helper, removed).
Defaults unchanged: no product catalog, native tool or provider changes.

### DE33c decisions (2026-12-08)

30. **The model comes from the agent, resolved by a lookup.** Pi asks
    `api.agent(context).model` and `api.models.getModel`. The tool reads
    the `model` of the call's phase agent (`DurableToolApi.agent()`, DE34b
    decision 12; DE34d replaced DE33c's read of the committed `pi.agent`
    through the scheduler's private session) only when the file is an
    image, and resolves it with `models.find(provider, model_id)`:
    `create_read_tool(images=None, models=None)` takes any lookup and
    defaults to the built-in catalog. Without an agent model, an agent
    (a scheduler without an agent source), a tool API (the ordinary loop)
    or a catalog row, the model takes images within the defaults, as Pi's.
    Native rows have no per-model image limits (decision 6).
31. **Thrown errors as DE33b.** An offset past the end, a file that keeps
    changing, an environment `FileError` and a missing environment are
    returned as Pi's Harness stores them (error result, `tool_error`
    diagnostic with the message), so the task ends `completed` where Pi's
    ends `failed`: the same open question as decision 14, still DE33d's.
    Other exceptions propagate (the fixed `invocation_exception` cause).
    Once the call is cancelled the error propagates and the call settles
    `interrupted`. A `FileError`'s message is the environment's (the local
    one gives `strerror`, Node gives `ENOENT: ...`); the comparison covers
    only `read`'s own messages.
32. **Pi's truncation, in the durable package.** Pi durable's
    `truncateHeadOf` differs from the coding agent's `truncateHead` (which
    native ports) when only a final newline crosses the byte limit
    (`bytes`, not `lines`); `coding_tools/truncate.py` has Pi durable's
    rule and `characterEnd`, and native's `truncate.py` is unchanged.
33. **Numbers as JavaScript reads them.** The input schema is Pi's (open
    object, `number` offsets and limits), so the definition is `foreign`. A
    JSON number becomes a double before any arithmetic (an integer beyond
    the double range is `Infinity`), selection follows `slice`, and every
    number in a message is printed as `String(number)` does.
34. **The capture is a test fixture.** As decision 17, the capture runs on
    a pinned checkout by hand (`node --conditions=source`, the checkout's
    workspace packages resolvable); `coding-tools-v1` (DE33g) makes the
    tool comparison a reference phase.
35. **Paths are the tools'.** `coding_tools/path_utils.py` ports
    `path-utils.ts` on the environment (`resolve_tool_path` for DE33d,
    `resolve_read_tool_path`); native's `path_utils` is not used, since the
    durable rule resolves through `env.absolute_path` and asks
    `env.exists`.
36. **One result type.** DE33a's `ReadResult` also carries a text block and
    `details`; `as_tool_result` makes text the unsigned output text and an
    image the result's one block, as before.

## DE33d acceptance

`tests/durable/test_coding_tools_write_edit.py` (Pi `tools.test.ts`
"write" and "edit" on `LocalExecutionEnv`; each concurrent promise is a
thread) and `tests/durable/test_coding_tools_write_edit_receipt.py`:

- **Pi's cases**: no environment ("fail with an ordinary error"); writes
  creating parents; the queue locked until an aborted write and an aborted
  edit write settle; disjoint edits with both diff formats (the exact patch);
  the argument repair through the tool's `prepare_arguments`; overlaps,
  missing and duplicate text leaving the file; concurrent edits through a
  canonical path and a symbolic link, through two environment objects of
  one file system, a new file through a symbolically linked directory and
  its real path, a missing name with a backslash, two file systems that do
  not wait for each other; edits through a symbolic link (the link stays);
  BOM and CRLF.
- **Native additions**: Pi's open schemas; `@` and Unicode spaces in a
  path; a lone surrogate written as U+FFFD; an environment error's message;
  a call aborted while it waits gives up in its turn without writing; a
  call aborted before it starts takes no slot; `edit` of empty edits, a
  missing file, a directory and a link to a directory with Pi's messages;
  the key of a missing file under a symbolically linked directory; no slot
  left after any case.
- **Durable** (Memory and SQLite): a write, an edit whose arguments the
  tool repairs and a duplicate match settle through `Conversations(env=…)`
  with Pi's texts, details and the `tool_error` result, the file keeps BOM
  and CRLF, a reopen projects the same results; without a builder both
  tools answer `No execution environment is configured`. A Session close
  while a write holds its slot: the write settles, the slot is released,
  after the reopen the unsafe call ends `interrupted` and the next round's
  write of the file runs at once. SIGKILL (SQLite, child process, the hook
  blocks after the kill) inside the environment's write, before it writes
  and after it wrote, for both tools: two reopens read the same running
  call; resumed in a new process it settles `interrupted`, the environment
  saw one write only, and the file holds the whole old or the whole new
  content.

Without the change both files fail at import (no `coding_tools.file_tools`
or `coding_tools.mutation_queue`). Defaults unchanged: no product catalog,
native tool or provider changes; nothing installs the tools (DE33g).

### DE33d decisions (2026-12-08)

18. **Failures are returned; the task ends `completed`.** This answers
    decision 14's question. Every failure Pi's `write` and `edit` throw
    (`require_env`'s, an argument the tool refuses, an environment error,
    an edit that does not apply, `Operation aborted`) is the error result
    with the `tool_error` diagnostic and Pi's message. A dedicated
    exception that the executor maps would change `tool_execution.py`, a
    module every tool shares, for one difference that no consumer reads:
    the tool task's terminal status (`completed` here, `failed` in Pi).
    DE33g's comparison declares that difference; the stored result and the
    conversation are the same. Other raises keep the fixed
    `invocation_exception` cause.
19. **A thread queue, waiting blind to the abort.** Native tools run on
    worker threads, so the queue is a lock and one event per key (the last
    slot); a call takes its slot under the lock before it waits. As Pi's
    `await previous`, the wait does not observe the cancel event: an
    aborted holder keeps the slot until it settles, and an aborted waiter
    enters its turn and gives up at its first check. The queue keeps
    nothing durable: a reopened Session or new process starts empty, and a
    call cut by a close releases its slot when its thread settles.
20. **The write's atomicity is the environment's.** The tools write the
    whole text in one `write_file`; the local environment writes in place,
    as Node's `writeFile` does. A cut between the tool's steps (the cases
    above) leaves the whole old or the whole new content; a kill inside one
    write call can leave a partial file, in Pi as here. A write through a
    temporary file and a rename would be an environment method or a
    different `write_file` (DE32b owns `env/`); DE33d adds neither.
21. **Path helpers beside the tools.** `normalize_tool_path` and
    `resolve_tool_path` (Pi `path-utils.ts` `resolveToolPath`) live in
    `file_tools.py`, so DE33d does not touch DE33c's module; DE33c's
    `resolveReadToolPath` may move them into one module.
22. **Open schemas, declared fields read.** The schemas set
    `additionalProperties: true` (Pi's `{ open: true }`); native's
    validator passes the declared properties only, where Pi passes the
    whole object. The tools read only declared properties, so the
    behaviour is the same.
23. **An aborted write shows the environment's message.** When the cancel
    event is set before `write_file` runs, the local environment answers
    `aborted` (its message is `aborted`), which `write` reports as is; Pi's
    Node environment reports its own abort text. `edit` maps an
    environment error to `Could not edit file: …. Error code: aborted.`, as
    Pi's `editAccessError` does. A call aborted before it starts meets the
    abort while it resolves its queue key (`canonical_path`), so both
    tools show the environment's `aborted` message there, as Pi's
    `canonical` throws the environment's error (review round 1).

Review (Opus 5.5, high, baseline `94010bb5`): round 1 converged with two
suggestions (the pre-start abort message pinned and documented, a DE33a
note moved back under its section); no Critical or Warning.

## DE33e acceptance

`tests/durable/test_coding_tools_bash.py` (Pi `tools.test.ts` "powershell"
and "bash" over a minimal call context, Pi's `fakeApi`) and
`tests/durable/test_coding_tools_bash_receipt.py` (Memory and SQLite):

- **PowerShell** ("runs the command with pwsh as one argument, forcing
  UTF-8 output", "falls back to Windows PowerShell and reports the last
  start failure", "answers a nonzero exit with an error result carrying
  the exit code"): the argv, the prelude and the prefix; the fallback's
  order; the last `spawn_error`'s message as the `tool_error`; chosen
  `programs`.
- **Bash** ("passes the retained window to the environment and forwards
  what it skipped", "streams combined stdout and stderr, returns no output
  of its own, and repeats it with the exit code", "answers a nonzero exit
  with an error result, and throws on a timeout, after streaming the
  output", "reports the spill of a command that times out", "prepares
  command, cwd, and an explicit environment with the call's api",
  "supports command prefixes", "streams every byte and spills complete
  output beyond the default limits", "does not spill output within the
  limits"); the environment's `cwd` and variables by default; Pi's
  descriptions and schemas.
- **Timeouts and failures**: 0, negative, NaN, ±infinity, a 400-digit
  integer (Infinity in Pi) and values above 2147483.647 refused before
  anything runs, the largest accepted; no environment; an abort the call
  did not ask for (`Command aborted`); the call's own abort raising;
  another execution error's message; a raising `prepare`.
- **Skips on the retained tail**: a skip followed by a chunk larger than
  the window leaves exactly the text and counts the omitted text itself
  would have (lines, one long line, an open line, multi-byte text); an
  impossible skip is `invalid_progress`.
- **Durable** (Pi `harness-tools` "answers a failing command with its
  retained tail and diagnostics in order", `harness-structured-output`
  "gives callers of bash its retained output and exit code, also for a
  nonzero exit", `harness-tools-recovery` "answers a real bash command
  interrupted by close and reopen"): the stored result starts at
  `line-1001`, its diagnostics are `full_output`, `exit_code`, `truncated`
  in that order and the spill holds every line; nested callers get
  `{output, truncated, exitCode}` for a zero and a nonzero exit; the
  environment receives the call's window and a skip is counted as dropped
  in the stored result; a Session close kills the command's group, the
  store reopens (SQLite: no copy of the guard survives) and the call ends
  interrupted, run once; a completed guarded call leaves no guard behind.
- **Host death** (SQLite, a child process, the output hook blocks after
  the kill): a writing command dies of SIGPIPE and the store reopens; a
  silent one outlives the host, and every reopen is refused with
  `StoreGuardHeld` naming the call (`invocation=pipy-tool-…`), the shell's
  pid and group and "no recorded completion" (decision 29 of the DE32b
  work order). Once the test kills that group by its exact id, two
  reopens read the same running call and the call settles interrupted
  without a second run.
- **The seam**: launches nest and restore, belong to the calling thread
  only, and a program that cannot start releases its reserved record.

Without the change both files fail at import (no `coding_tools.bash`, no
`env.launch`). Defaults unchanged: no product catalog, native tool or
provider changes; nothing installs the tools.
Review (Opus 5.5, high, baseline `94010bb5`): round 1
`SUGGESTIONS_ONLY`, one suggestion (a timeout below 1e-4 s printed in
Python's exponent form, where JavaScript prints `0.00001`), fixed by
reusing the ECMAScript formatter of `compaction.py`, with a test. The
local shell's own `timeout:<n>` message has the same approximation; it
belongs to the environment (DE32b) and is left there.

### DE33e decisions (2026-12-08)

24. **A thrown error is returned.** As DE33b decision 14, every case Pi's
    tool throws becomes the error result Pi's Harness stores: no output of
    its own (`RETAINED_OUTPUT`, so the streamed output stays) and a
    `tool_error` diagnostic with Pi's message. The tool task then ends
    `completed`, where Pi's ends `failed` (`Tool bash threw`); DE33d
    decides that ending for all coding tools. Two cases raise instead: the
    call's own abort (Pi rethrows it; the call does not settle) and a
    raising `prepare`, whose host text stays out of the store (the fixed
    `invocation_exception` cause).
25. **`prepare` is synchronous** and takes `(execution, context)`: the
    tool runs on a worker thread (decision 5), and the context is Pi's
    `api` (its `env`, `cancel_event`, task API); Pi's `Context` argument
    has no native use.
26. **The guard reaches `exec` through a thread-local seam.** DE16i's
    guard needs the shell to inherit the store's guard descriptor, which
    only the code that starts the process can pass. `env/launch.py` holds
    the calling thread's guard (`guarded_launches`), and the local
    environment's `_spawn` starts through `launch(popen)`; no environment
    method or option is added, and the Shell protocol is unchanged. The
    tools are `bash` and `powershell` (`tool_execution.SHELL_TOOLS`): the
    executor gives both the store's `BashInvocation` and marks completion
    after a normal return, as for the ordinary `bash`. A remote
    environment's commands do not die with the host and never launch
    through the seam. This touches the local adapter by one call; the
    DE32b overlap rule ("DE33 never adds an environment method") holds.
27. **The window is the host's.** `DurableToolContext.output_window` is
    the native retained tail (50 KB, 2000 lines) with the reporter's own
    pacing (200 ms, 128 KiB/s; Pi passes its `outputIntervalMs` setting,
    which the native reporter does not read). DE33f makes the window
    follow each tool's `outputLimits`.
28. **A skip is counted, not replayed.** `Tail.skip(bytes, newlines,
    ends_with_newline)` adds the omitted bytes and lines to the dropped
    counts and empties the window, which the environment's contract
    (the chunk after a skip exceeds the window) makes exact; a test pins
    it against appending the omitted text. `DurableToolContext.output(text,
    skipped)` is Pi's `api.output`.
29. **Structured output keys are Pi's** (`fullOutputPath`, `exitCode`),
    not the ordinary `bash`'s snake case; the declared schema is Pi's
    `shellStructuredOutputSchema`. The input schemas are foreign-mode JSON
    Schema (Pi's open objects with a `number` timeout, which the native
    strict subset cannot express).

## DE33f acceptance

`tests/durable/test_tool_output_windows.py` (Pi chord's `boundOutput`,
`OutputBuffer` and `sanitizeOutput`, and Pi `harness-tools` cases in a
durable run, Memory and SQLite):

- **Pi's rules**: `boundOutput` keeps whole lines and the final newline
  (`"l\n" * 2100` keeps 2000 lines and drops 200 bytes, head and tail),
  cuts one long line on a character boundary, and the tail keeps the first
  line that starts in the byte window; a window streamed in seeded random
  chunks (multi-byte, astral, empty lines) equals the bound of the whole
  text for both ends and keeps bounded memory; a skip counts what the
  environment omitted (Pi: 3 lines, 18 bytes) and needs a tail window;
  running output is sanitized.
- **Pi's limits on a registration** (`OutputLimits(pi=True)`): "uses
  retained output and the last details when the result omits them, with
  diagnostics in order" (`maxLines: 2`, the head and `Output truncated to
  its beginning: 1 lines, 7 bytes dropped` last); "offers the tail window
  … not a head window, and accepts skipped output" (the environment gets
  the tail window with the host's pacing, a head tool gets none); "bounds
  explicit text content and keeps other content" (image kept, text cut
  with the diagnostic, no `[tool output truncated]`, the stored fact
  whole); "applies the default output limits" (2500 lines keep `1`…`2000`,
  500 lines and 2500 bytes dropped); "sanitizes running output but keeps
  explicit result content"; a calling tool reads Pi's bound; a SQLite
  reopen projects the same text from the stored fact without the
  registration; a Session close that cuts a call with a full head window
  ends it interrupted with that window, no second cut and Pi's slot
  diagnostic `Output truncated: 100 lines, 200 bytes dropped`; a tool that
  raises after 2100 lines answers with its head window and `Output
  truncated to its beginning: …` before the failure text; the coding
  `bash` with `OutputLimits(retain="tail", pi=True)` answers 3000 lines with
  `line-1001`…`line-3000\n` and `Output truncated to its end: 1000 lines,
  8893 bytes dropped` after `full_output` and `exit_code` (Pi
  `harness-tools` coding-tools case).
- **Defaults unchanged**: a registration without limits keeps the native
  tail window, its environment window and the `to its end` diagnostic;
  native limits keep `[tool output truncated]`
  (`test_tool_output_limits.py`), and DE33e's bash cases pass unchanged.
- **The comparison**: the native fixture of `retained-tool-reporting-v1`
  declares Pi's limits, so the 2100-line case keeps `"l\n" * 2000` with
  200 bytes dropped on both sides and the signed case is bounded with the
  `truncated` diagnostic on both sides. The common observables now pair
  the whole text, the full diagnostic message and the signed case's
  diagnostic; the raw differences
  `head-versus-tail-retained-window-bytes-and-final-newline` and
  `explicit-output-bound-notice-versus-truncated-diagnostic` are removed.
  The reference side was not re-run here (the pinned Node runtime is
  v26.13.0); its projection changes only by those pairings.
  Follow-up (2026-12-09): the manifest's `comparison_scope` still listed
  both removed differences, so the runner's `configuration()` refused
  this phase and its descendants while the tests stayed green (none
  called it). The manifest now matches `reporting_values.SCOPE`, and
  `test_comparison_configurations.py` calls `configuration()` for every
  comparison script, so such drift fails in ordinary pytest.

Without the change the test file fails at import (no
`tool_output_window`). Review (Opus 5.5, high, baseline `ee970e0e`):
round 1 one Warning (a raising tool's cut window said nothing), round 2
one Warning (that row twice after a settled window) and a suggestion
(the hooks' `kept` gate), round 3 one Warning (a tool's own `truncated`
code hid the row), each fixed with a test; the loop stopped at round 3
(the count did not fall); a further review of the round-3 delta (Opus 5.5,
high, baseline `8c23c086`) came back CLEAN with no findings. Open: a test
that an `afterTool` hook replacing a raising tool's output drops the row
(round 3 suggestion; DE33g adds it). Defaults unchanged: no product catalog, native
tool or ordinary-host change; nothing installs the coding tools (DE33g).

### DE33f decisions (2026-12-08)

37. **Pi's reporting is opt-in per registration.** `OutputLimits` takes
    `pi=True`; such limits follow Pi in full: the live window has the
    registration's limits with `head` as the default end, Pi's
    `boundOutput` bounds the result and the `truncated` diagnostic says
    so. A registration without limits, or with native limits (DE24e2),
    keeps native's tail window, `truncate_tail` and the `[tool output
    truncated]` notice, so no existing tool changes. DE33g gives the coding
    tools `OutputLimits(pi=True)` (`read`, `write`, `edit`) and
    `OutputLimits(retain="tail", pi=True)` (`bash`, `powershell`). The
    ordinary host has no per-tool limits (its tools are native), so its
    `RetainedOutputWindow` keeps the tail.
38. **Pi's chord rules in their own module.** `tool_output_window.py`
    ports `boundOutput`, `OutputBuffer` (as an immutable value the
    reporter swaps under its lock, like `Tail`), `tailMargin` and
    `sanitizeOutput`; `tools/truncate.py`, `Tail` and the scheduler are
    not changed. Pi's tail differs from native's (it keeps the final
    newline: 8893 bytes dropped where native drops 8894), which is why
    the rule follows the limits and not the end alone.
39. **The fact stays whole; the diagnostic is stored.** As DE24e2, the
    stored outcome keeps the tool's whole text, and the limits are stored
    with `"bound": "pi"`. The `truncated` diagnostic of an explicit
    output is computed after the hooks with the other Harness diagnostics
    (Pi `finalResult`: before `invalid_structured_output`), so the
    projection bounds by Pi's rule and adds no notice; a reopen projects the
    same text without the registration. The retained window's diagnostic
    is reported when the tool returns, as before (DE13b), now naming the
    kept end.
40. **Only a tail window reaches the environment.** `output_window` is
    the registration's tail with the host's pacing (decision 27; Pi's
    `outputIntervalMs` setting has no native counterpart) and `None` for
    a head window, as Pi's `api.outputWindow`. The comparison's
    `timing-and-capacity-policy` difference and its gate stay with DE26.
41. **Interrupted calls under Pi's limits.** The recovering task's
    resolved registration supplies its Pi limits, so the retained window
    is bounded by Pi's rule, and the slot's truncation is rebuilt without
    the kept end (`Output truncated: N lines, M bytes dropped`) while the
    hooks keep the output, as Pi's `afterHarnessResult` does. Without a
    resolved registration with Pi's limits the native projection applies.
    The progress document accepts a Pi window within the native bound
    (`within_bound`), which a head window's final newline needs. A tool
    that raises gets its retained window as before, and under Pi's limits
    the window's `truncated` diagnostic with the kept end (Pi's thrown
    tool keeps the retained output and says what it dropped; review
    round 1), once: not when the window already reported it on return and
    the result was refused afterwards, and not when a hook replaced the
    output (review round 2); only the Harness's own trailing row counts
    as already reported, a tool's own `truncated` code does not (round 3).
42. **Text blocks are bounded as native slices them.** A result with
    several text blocks is bounded over its joined text and sliced back
    into the blocks (`_projected_blocks`), as for native limits; Pi
    replaces them by one bounded item. Results with one text block, which
    every coding tool returns, are the same; DE33g's comparison pairs
    them.

## DE33g acceptance

`tests/durable/test_coding_tools_install.py` (Memory and SQLite; product
sessions and the SIGKILL cut are SQLite), `tests/durable/test_coding_tools_comparison.py`
and `tests/durable/test_coding_tools_phase.py`:

- **The extension.** `create_coding_tools()` is `coding-tools` with `read`,
  `write`, `edit`, `bash` in Pi's order, each an executable registry tool
  with implementation `pi.coding.<tool>`, revision
  `declaration_revision(definition)` (`sha256:`), replay `unsafe` and Pi's
  limits (`tail` for `bash`); neither `callers` nor `deferred`. Two builds
  give the same revisions; `read` with a processor gets another one (its
  description lists BMP), the others keep theirs.
  `coding_tool(create_powershell_tool())` is `pi.coding.powershell` with
  the tail limits and installs beside the extension.
- **Agent registry.** Installed into an agent's registry, the model is
  offered the four tools and calls each once on the conversation's local
  environment: `read` returns the file, `write` creates `new/b.txt` with
  its parent, `edit` replaces a block, `bash` prints; a SQLite reopen
  projects the same four results.
- **Product catalog.** A product session created with that agent captures
  the four tools (header rows with `pi.coding.<tool>`, the revisions,
  `unsafe`) and runs the model's `read` as captured; it builds no
  environment (decision 44), so the result is Pi's `No execution
  environment is configured`. Reopened with `read` declared with a
  processor, a fresh run is refused `incompatible`; reopened as created, it
  runs.
- **Recovery under a changed revision.** SIGKILL right after the `write`
  intent commit (a child process): the stored intent names
  `pi.coding.write`, its revision and `unsafe`. Reopened with the same
  extension, or with `write` declared anew (another revision), the call
  settles `interrupted` and nothing is written.
- **The comparison** (`coding-tools-v1`): 70 cases over Pi's `fakeApi` and
  a fake environment written twice with the same rules, captured from Pi
  durable 1.5.0 on Node v26.13.0
  (`tests/fixtures/durable/coding-tools-v1.expected.json`); every native
  observation (result, streamed and reported output, `exec` calls with
  their options, files afterwards) equals Pi's under the declared
  projections of decision 46, the extension's declarations equal Pi's byte
  for byte (with and without a processor, and `powershell`), and every
  result has at most one text block on both sides (decision 42). A changed
  capture fails; the phase script refuses a changed closure, an unverified
  reference, a runtime drift and invalid output (child processes replaced).
- **DE33f follow-up.** An `afterTool` hook that replaces a raising tool's
  output drops the window's `truncated` row
  (`test_tool_output_windows.py`); without the `kept` gate the row stays
  and the case fails.

Without the change the install and comparison files fail at import (no
`coding_tools.extension`); the DE33f follow-up passes on the DE33f code and
fails with the gate removed. The phase ran: over a verified reference
(`durable_pi_comparison.py reference` on Node v26.13.0, npm 11.20.0, from
the official `node-v26.13.0-darwin-arm64.tar.gz`, SHA-256
`d38bd5e5a2ddce6bbb5ce45e46e208337da4d51fffe611e567fd32073d6439f6`,
checked against the release's `SHASUMS256.txt`, unpacked in the worker's
folder, nothing installed globally),
`scripts/durable_coding_tools_comparison.py` exited 0.
Defaults unchanged: no product default; the built-in catalog stays native.
Review (Opus 5.5, high, baseline `5fbdb838`): round 1 one Warning (the
phase script compared the capture without key order, so it did not back
the byte-for-byte declarations), fixed: the script compares the
extension's declarations in their key order, with a test that a reordered
schema key is a mismatch, and the phase reran with exit 0; round 2 (the
delta) clean.

### DE33g decisions (2026-12-08)

43. **Registrations as MCP and extension tools have them.** Each coding
    tool's registration is built by `coding_tool(port)`: implementation
    `pi.coding.<tool>`, revision `tool_adapters.declaration_revision` (the
    rule DE24e2a gave MCP and extension tools: description, input and
    output schema), `unsafe`, Pi's limits (decision 37). The revision
    follows what the model is told, so `read` with a processor is another
    revision; a code change that keeps the declaration keeps the revision,
    which is harmless while every coding tool is `unsafe` (nothing
    replays). Pi's `createPowerShellTool()` returns a registration and
    native's `create_powershell_tool()` a port, so `coding_tool` is the
    public way to install `powershell`; the extension does not hold it, as
    Pi's does not. `create_coding_tools` also takes `models` (decision 30).
44. **Product sessions build no environment.** A product session's tool
    task gets no `Conversations(env=...)` builder, so its coding tools
    answer Pi's `No execution environment is configured`. The catalog,
    identity and recovery rules apply as for any registry tool (DE24e2b).
    Giving product hosts an environment belongs with switching their
    default catalog (decision 1): DE42/DE43.
45. **Pi's schema JSON byte for byte.** `write` and `edit` declared
    `additionalProperties: true` (decision 22); pi-schema writes no such
    key for an open object, so the model saw other JSON than Pi's. The
    schemas are now Pi's in Pi's key order and the definitions `foreign`,
    like `read` and `bash`; the foreign validator passes further
    properties, as Pi's does, and the tools read only declared ones. This
    changes the revisions of `write` and `edit`, which nothing stored yet.
46. **The comparison is at the tool boundary.** Each call runs
    `tool.execute` over Pi's `fakeApi`, as Pi's own `tools.test.ts` does;
    the Harness half (stored results, rendered diagnostics, receipts,
    reopen and recovery) is pinned by DE33a–f's receipt tests and
    `retained-tool-reporting-v1`. Projections, each an earlier declared
    difference: a thrown error equals pipy's `tool_error` result
    (decisions 14, 18, 24, 31; the task ending stays outside); reported and
    returned diagnostics form one list in Pi's Harness order, `warn` is
    `warning` (decision 7); an empty text result has no item; an image the
    processor re-encoded keeps only its MIME type and dimensions
    (decision 2).
47. **The fake environment is the comparison's.** Written twice with the
    same rules (files under `/work`, a fixed mtime, Node-style error
    messages, scripted `exec` runs and an installed-programs list), so an
    environment's own wording (decision 31) is not compared; the real
    adapters' conformance is DE32b's. Text over 4096 UTF-8 bytes and image
    data are recorded by SHA-256 and size.
48. **Photon on the calling thread.** The capture builds the processor
    with `createPhotonImages(wasm)` (the `photon_rs_bg.wasm` of the
    snapshot's installed package), not `createNodePhotonImages`'s worker,
    so the source resolver covers every module; the algorithm is the same.
    EXIF orientation is not in the phase (its fixtures need a JPEG or WebP
    encoder); DE33a pins Pi's orientation rules and notes.
49. **The rows.** P34 (built-in tools and images), U53 (`read`'s
    text-or-image structured output) and the P15 image cell (recovered
    attachment fidelity: the image result equal to Pi's here, its receipt,
    reopen and SIGKILL in DE33a) pass this phase; like P35 (DE34e) they
    close when a delivered revision carries `just test-full` and the pinned
    chain.

