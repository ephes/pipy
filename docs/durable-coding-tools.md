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
changes a default. A host installs the tools with `create_coding_tools()`
([installing](#installing-the-coding-tools-de33g)); phase
`coding-tools-v1` compares them with Pi's
([comparison](#the-pinned-comparison-de33g)).

## Images (DE33a)

What `read` does with an image (the `read` tool below uses these rules
for a file whose content is an image):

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
  U53). The diagnostic reads `Read image file shots/a.png [image/png].`,
  followed by `Converted from image/bmp to image/png.` or `Resized from
  4000x1000 to 2000x500. Multiply coordinates by 2.00 to map them to the
  original.` as they apply. For a model without image input, `details` is
  `{"imageUnsupportedByModel": "<model id>"}`; the text does not say it,
  because the stored result outlives a switch to another model. `read_image.as_tool_result` makes it a native
  tool result and reports the diagnostics through the tool context, so the
  durable projection shows them after the content:

  ```text
  <harness>
  [info (image)] Read image file shots/a.png [image/png].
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

## Read (DE33c)

`read.create_read_tool(images=None, models=None)` is Pi durable's `read`
as a native tool port (`read`, schema mode `foreign`: `offset` and `limit`
are any numbers). It reaches the file only through the call's
environment (`ToolContext.env`, DE32b2); without one the call is an error
result `No execution environment is configured`. Install it as a registry
tool, for example
`executable_tool(ToolRegistration(create_read_tool(), "pi.coding.read", "1", "unsafe"))`;
nothing installs it by default (DE33g adds the extension).

- **The path** (`path_utils.resolve_read_tool_path`, Pi 1.12): the path as
  written is tried first, then the spellings a model commonly gets wrong: a
  narrow no-break space before `AM.`/`PM.` (macOS screenshot names), the NFD
  form, a curly apostrophe, both, and the same with every Unicode space as a
  plain one. The first that exists is read, and messages name it. Only the
  given path is varied, never the working folder; a `file://` URL is varied
  name by name. A look-up that fails for another reason than absence (a file
  where a folder was expected) ends there. Without a match, the path as
  written.
- **The text** equals decoding the whole file as UTF-8 (a leading BOM
  dropped, invalid bytes as U+FFFD), splitting on `\n` and selecting the
  lines from `offset` (1-based) for `limit` lines as JavaScript's `slice`
  does, bounded to 2000 lines or 50 KB. It is read from one binary reader:
  one line scan (DE32a) and the head of the selection, so a large file
  costs a scan plus about 64 KiB.
- **Remarks are diagnostics**, the content is only the text:

  ```text
  Line 1
  ...
  Line 2000
  <harness>
  [info (truncated)] Showing lines 1-2000 of 2500. Use offset=2001 to continue.
  </harness>
  ```

  `details.truncation` holds Pi's truncation values (without the text). A
  first line over 50 KB shows its first 50 KB (on a character boundary)
  with a `warning`: `Line 1 is 78.1KB, exceeds the 50.0KB limit; showing
  its first 50.0KB. Use bash: sed -n '1p' long.txt | tail -c +51201`. A
  `limit` that leaves lines gives `[info] 40 more lines in file. Use
  offset=61 to continue.`
- **The structured output** is the text, or for an image its block
  (`READ_STRUCTURED_OUTPUT_SCHEMA`, bridge U53).
- **Images** follow the rules above. Whether the model takes images comes
  from the `model` of the call's phase agent (`api.agent()`), resolved
  with `models.find(provider, model_id)` (default: the built-in catalog);
  without one (also without an agent source), images are taken within the
  defaults.
- **A file that changes while it is read** (size or mtime) is read once
  more; a text file that only grew (a log) keeps the lines scanned first.
  A second change is an error: `a.png changed while it was read`.
- **Errors** (an offset past the end: `Offset 100 is beyond end of file (3
  lines total)`, a file the environment cannot open, a second change) are
  error results without output and with a `tool_error` diagnostic, as Pi's
  Harness stores a thrown error; once the call is cancelled the error
  propagates and the call settles interrupted.

The stored result keeps its text, diagnostics and details across a reopen,
and a crash while the tool reads leaves the `unsafe` call to settle
interrupted without reading again. Tests:
`tests/durable/test_coding_tools_read.py` (the values of Pi durable's own
`read` over its differential cases, captured with
`scripts/durable_reference/read_text_capture.mts` into
`tests/fixtures/durable/coding-read-v1.expected.json`),
`tests/durable/test_coding_tools_read_receipt.py`.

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
native tool ports with Pi's open schemas and descriptions; the schemas
are Pi's JSON, so the definitions are `foreign` and further properties
pass, as in Pi). `create_coding_tools()` installs them
([below](#installing-the-coding-tools-de33g)).

- **Through the environment only.** Each tool gets the environment with
  `require_env`. `write` takes the path exactly as written (a leading `@` and
  Unicode spaces are part of the name); `edit` finds an existing file as `read`
  does, and its messages and patch name the spelling found. `write` writes the content (the environment creates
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
## Shell tools (DE33e)

`bash.create_bash_tool(command_prefix=None, prepare=None)` and
`bash.create_powershell_tool(command_prefix=None, prepare=None,
programs=("pwsh", "powershell"))` are Pi's `createBashTool` and
`createPowerShellTool`: native tool ports that run a command through the
call's environment (`env.exec`, [execution environment](durable-env.md)).
Installing them in an agent or a catalog is DE33g; until then a host
wraps a port with `executable_tool(ToolRegistration(...))` itself.

- **Arguments.** `command` (a string) and an optional `timeout` in
  seconds; the schemas are Pi's open objects. A timeout must be finite,
  positive and at most 2147483.647 s, else nothing runs and the call is
  an error (`Invalid timeout: must be a finite number of seconds`,
  `Invalid timeout: maximum is 2147483.647 seconds`).
- **The command.** `command_prefix` goes before the command on its own
  line. The working directory is the environment's `cwd`, the variables
  the environment's; `prepare(execution, context)` may change
  `execution.command`, `cwd`, `env` and `inherit_env` (a `BashExecution`)
  before it runs, and gets the call's context (its `env`). `bash` runs
  the command through the environment's shell; `powershell` runs
  `[program, "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
  "Bypass", "-Command", script]` for each program in turn, skipping one
  that cannot start (`spawn_error`), where the script is the UTF-8 output
  prelude and the command. PowerShell's telemetry is off
  (`POWERSHELL_TELEMETRY_OPTOUT=1`) unless `prepare` sets the variable.
- **Output.** Every decoded chunk of both streams goes to the call's
  retained output as it arrives (`context.output(text, skipped)`). The
  call passes its window to the environment (`context.output_window`: the
  last 50 KB or 2000 lines, sampled every 200 ms at 128 KiB/s, or the
  registration's own tail under Pi's limits, see
  [output windows](#output-windows-de33f)); an
  environment that omits what the window drops reports it, and the
  retained output counts it as dropped, exactly as if it had kept it. The
  result is the retained output, followed by the diagnostics:

  ```text
  line-1001
  …
  line-3000
  <harness>
  [info (full_output)] Full output: /tmp/tmp-…/pi-output-….log
  [error (exit_code)] Command exited with code 7
  [warning (truncated)] Output truncated to its end: 1000 lines, 8894 bytes dropped
  </harness>
  ```

  Past 50 KB or 2000 lines the complete output is spilled to a file the
  `full_output` diagnostic names. A nonzero exit makes an error result
  with the `exit_code` diagnostic. The structured output, which a calling
  tool gets, is `{"output", "truncated", "fullOutputPath"?, "exitCode"}`.
  For a call another tool made (`context.caller == "tools"`, such as a
  code mode script's) `output` is the whole output up to 1 MiB, read back
  from the spill file (Pi 1.12); a longer one keeps its first and last
  512 KiB around `[... N bytes omitted ...]`. For a model's call, whose
  structured output nobody reads, and when the file cannot be read, it is
  the retained output again.
- **Failures.** A timeout (`Command timed out after <n> seconds`; when the
  shell had already exited and only a background process still held its
  output, the message adds the shell's exit code and when it exited), an
  abort the call did not ask for (`Command aborted`), a call without an
  environment, a program that cannot start and any other environment
  error are error results with the retained output and a `tool_error`
  diagnostic carrying the message, which is what Pi's Harness makes of
  the tool's throw. The call's own cancellation (the Session closes) stops
  the command and the call does not settle; after the reopen it ends
  interrupted, as every unsafe call does. A `prepare` that raises fails
  the call with the fixed cause, as any raising tool.
- **Host death.** On a SQLite store a `bash` or `powershell` call
  launches through the store's guard (DE16i): a command that outlives a
  killed host keeps the store from reopening, and the refusal names the
  call and the command's process group, until that group is gone; see
  [execution environment](durable-env.md#commands-and-durable-calls).

Tests: `tests/durable/test_coding_tools_bash.py` (Pi's `tools.test.ts`
cases over a minimal call context, the timeout rules, the skip
accounting, the launch seam) and
`tests/durable/test_coding_tools_bash_receipt.py` (Memory and SQLite: the
failing command with its tail and diagnostics in order, nested callers'
structured output, the window and a skip through the real reporter, a
Session close, and a SIGKILL of the host with a writing and a silent
command).

## Output windows (DE33f)

Pi's Harness keeps each tool's running output in a window of the tool's
`outputLimits` (50 KB and 2000 lines by default, the beginning unless the
tool declares `retain: "tail"`, as `bash` and `powershell` do) and says
what a result lost with a `truncated` diagnostic. A registration asks for
that with `OutputLimits(pi=True)`:

```python
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.durable.tool_output_values import OutputLimits

ToolRegistration(port, "pi.coding.read", revision, "unsafe", OutputLimits(pi=True))
ToolRegistration(
    bash, "pi.coding.bash", revision, "unsafe",
    OutputLimits(retain="tail", pi=True),
)
```

- **While the tool runs** the retained output is the window of those
  limits (Pi's `OutputBuffer`, `durable/tool_output_window.py`), with
  escape sequences and control characters removed. Only a tail window is
  offered to the environment (`context.output_window`); a head window gets
  `None`, so the environment delivers everything.
- **The result** is bounded by Pi's `boundOutput`, which keeps whole lines
  and the final newline. A cut adds the `truncated` diagnostic instead of
  native's `[tool output truncated]` notice:

  ```text
  1
  …
  2000

  <harness>
  [warning (truncated)] Output truncated to its beginning: 500 lines, 2500 bytes dropped
  </harness>
  ```

  For `bash` with 3000 lines the result starts at `line-1001`, ends with
  `line-3000` and its newline, and says `Output truncated to its end: 1000
  lines, 8893 bytes dropped` after `full_output` and `exit_code`.
- **Stored** is the whole text, as for native limits, with the limits
  (`"bound": "pi"`) and the diagnostic, so a reopen projects the same
  text without the registration. A call cut by a close or a crash ends
  interrupted with its retained window and Pi's `Output truncated: N
  lines, M bytes dropped`; a tool that raises answers with its retained
  window and the `truncated` diagnostic naming the kept end.

A registration without limits, or with native limits, keeps the native
tail window and notice; nothing changes for existing tools. Tests:
`tests/durable/test_tool_output_windows.py`.

## Installing the coding tools (DE33g)

`coding_tools.extension.create_coding_tools(images=None, *, models=None)`
is Pi's `createCodingTools({images})`: the extension `coding-tools` with
`read`, `write`, `edit` and `bash` as executable registry tools (DE24e1).
`images` is the processor `read` prepares images with
(`pillow_images()`); `models` resolves the agent's model for `read`
(default: the built-in catalog). Every tool's registration is:

| Field | Value |
| --- | --- |
| implementation | `pi.coding.<tool>` |
| revision | `sha256:` of the declaration (description, input and output schema), as for MCP and extension tools (`tool_adapters.declaration_revision`) |
| replay | `unsafe` (Pi's default; no coding tool is replay-safe) |
| output limits | `OutputLimits(pi=True)` for `read`, `write`, `edit`; `OutputLimits(retain="tail", pi=True)` for `bash` and `powershell` |

`powershell` is not in the extension, as in Pi: `coding_tool(port)` turns
any coding tool's port into its registry tool, so a host adds
`Extension("powershell", tools=(coding_tool(create_powershell_tool()),))`.

```python
from pipy_harness.native.durable.coding_tools.extension import create_coding_tools
from pipy_harness.native.durable.coding_tools.pillow_images import pillow_images
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.registry import Registry

registry = Registry()
registry.install(create_coding_tools(images=pillow_images()))
agent = AgentSource(registry)
# The tools reach files and processes only through the call's environment,
# built from the conversation's agent `cwd`:
Conversations(session, env=lambda target: LocalExecutionEnv(cwd=target.cwd or "/"))
```

- **Agent registry.** A scheduler with that agent source offers the four
  tools to the model and runs each call on the conversation's environment.
  A conversation without an environment builder gets Pi's error result
  `No execution environment is configured`.
- **Product catalog.** A product session created or opened with the agent
  source captures the four tools into its catalog (DE24e2b): the stored
  header names `pi.coding.<tool>`, its revision and `unsafe`. A reopen
  whose tools declare otherwise (for example `read` with a processor,
  whose description then lists BMP) is a changed catalog, and a fresh run
  is refused `incompatible`. Product sessions build no execution
  environment yet, so their coding tools answer `No execution environment
  is configured`; giving product hosts an environment, like switching their
  default catalog to these tools, is a product decision (DE42/DE43).
- **Recovery.** A call cut after its intent settles `interrupted` without
  running, whatever the registry declares now: every coding tool is
  `unsafe`, and a changed declaration is another revision, so even a
  replay-safe wrapper would not rerun it under the new declaration. The
  intent keeps the revision the call ran under.

Tests: `tests/durable/test_coding_tools_install.py` (Memory and SQLite;
the product cases and the SIGKILL after the intent on SQLite).

## The pinned comparison (DE33g)

Phase `coding-tools-v1` runs Pi durable 1.12.0's `createCodingTools` tools
and `createPowerShellTool` and pipy's over the same 70 cases
(`scripts/durable_reference/coding_tools_cases.py`): text reads (offsets,
fractions, negative and huge offsets, truncation by lines and bytes, BOM,
CRLF, invalid UTF-8, an empty file), the path variants, images (PNG, GIF,
an animated PNG read as text, the size, dimension and format refusals, a
text-only and a vision model, and with the processor a pass-through, a
scaled PNG and a BMP made PNG), `write`, `edit` (argument repair, both
diffs and the patch, every edit error, BOM and CRLF, fuzzy quotes),
`bash` (streams, exit codes, the spill, timeouts and their validation,
aborts, the environment's window and skips) and `powershell` (the program
fallback), each also without an environment. A call runs over Pi's
`fakeApi` of `tools.test.ts` and an in-memory environment (`/work`, a
fixed mtime, scripted `exec` runs) written twice with the same rules
(`coding_tools_capture.mts` in Node, the test's `FakeEnv` in Python). Each
observation is the result (output, error flag, details, structured output,
diagnostics), what the tool streamed and reported, every `exec` call with
its options and the files afterwards; the extension's declarations (name,
description, schema JSON byte for byte, output schema, limits, replay) are
compared too.

All 70 cases and the declarations are equal under these declared
projections (earlier DE33 decisions): a thrown error is Pi's form of
pipy's `tool_error` result; reported and returned diagnostics form one
list, `warn` is `warning`; an empty text result has no item; an image the
processor re-encoded (Photon against Pillow) is compared by MIME type and
dimensions only; output limits are compared as what applies, because Pi names
its defaults for `read` and the shells and pipy leaves the fields unset. Every result has at most one text block on both sides,
so decision 42 (several text blocks) does not reach the coding tools.

```sh
uv run python scripts/durable_coding_tools_comparison.py \
  --reference "$scratch/current" --output "$scratch/coding-tools"
uv run pytest -q tests/durable/test_coding_tools_comparison.py \
  tests/durable/test_coding_tools_phase.py
```

The script attests the Pi side over a verified reference (exit 0 equal,
1 mismatch, 2 invalid evidence); the test compares pipy's side with the
committed capture `tests/fixtures/durable/coding-tools-v1.expected.json`
([reference runner](durable-reference.md#coding-tools-comparison-de33g)).
