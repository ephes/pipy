# DE32b — execution environment adapters

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
package `packages/durable`: code `src/env/` (`index.ts` with the
`ExecutionEnv`, `FileSystem`, `Shell`, reader, watch and listing types,
`decode.ts`, `node.ts` with `NodeExecutionEnv`, `node-watch.ts` with
`NodeFileWatcher`; `line-scan.ts` is DE32a), `src/testing/env-conformance.ts`
(`createEnvConformance`, the runner-independent cases every environment
must pass), `src/tools/env.ts` (`requireEnv`), and the environment
plumbing in `harness/harness.ts` (`buildEnv`), `harness/types.ts`
(`HarnessOptions.env`, `EnvTarget`, `ToolExecutionApi.env`,
`PromptInput.env`), `harness/tool.ts` (the environment built per call) and
`harness/generation.ts` (the environment of a prompt input). Tests:
`env-node.test.ts`, `env-node-conformance.test.ts` (the conformance
cases on `NodeExecutionEnv`, the watch limits, the chunked reader),
`env-node-spill.test.ts`, the environment cases of `harness-tools`
("builds the environment per call from the conversation's cwd…",
"answers a throwing environment with a tool_error result…"),
`harness-tools-recovery` ("reruns a safe tool with the environment of the
conversation's cwd at rerun…"), `harness-reports` ("…tell them from a
failing environment builder") and `harness-prompt`, and the examples
`28-sandbox-per-conversation.ts` and `30-reload-and-restart.ts`.
Plan row
[DE32b / DE31 + DE32a](2026-10-19-durable-execution-plan.md#milestone-c-full-workflows-python-codemode-and-host-facilities),
parity row P33 (execution environments) and the environment halves of
P26 (reload with watches) and P27 (bounded output and spills). They stay
OPEN until DE32b7's comparison closes P33 (it passes; P33 closes with the
delivered gates); P26 and P27 keep their other
owners (DE23, DE26, DE33). Docs: a new `docs/durable-env.md` (DE32b1 on),
[line scan](../durable-line-scan.md), [reload](../durable-reload.md).

Paths below are relative to `src/pipy_harness/native/durable/`.

## What Pi's execution environment is

Pi's Harness never touches files or processes itself. A host passes
`HarnessOptions.env`, a builder that returns an `ExecutionEnv` for a
conversation (its agent's `cwd`), and every tool call and prompt input
gets the environment built for it (`api.env`, `input.env`). The interface
is portable, so a container or a remote host can implement it:

1. **Results, not exceptions.** Every fallible operation returns
   `Result<T, FileError | ExecutionError>`; expected failures carry a code
   (`not_found`, `is_directory`, `invalid`, `aborted`, …; `timeout`,
   `spawn_error`, `callback_error`, …). Each call takes a `Context` whose
   abort signal cancels it.
2. **A file namespace with an identity.** `id` names the file system:
   equal ids see the same files at the same paths (every local Node
   environment is `node:local`). Paths resolve against `cwd` (`~`, `~/`,
   `file://`); `canonicalPath` is `realpath`.
3. **Readers bound to the opened file.** A `BinaryReader` reads byte
   ranges and scans lines (DE32a) of the file it opened, even after its
   path is renamed or replaced; `noFollow` refuses a final symbolic link.
   A `TextLineReader` and a paging `DirReader` stay bounded in memory.
4. **Watches with established coverage.** `watch(targets)` returns only
   once coverage is established, so a host that watches before it loads
   cannot miss a change made during the load; changes are `paths`,
   `overflow` (rescan everything) or `failed` (stop, with the error).
5. **A shell per command.** `exec` runs a string through the
   environment's shell or an argv without one, streams every decoded
   chunk with its stream, kills only that command's process tree on
   abort or timeout, can spill the raw output to a temporary file past
   byte and line thresholds, and may omit output outside the caller's
   `window` (reported as `skipped`). `cleanup` kills every command still
   running, for the owner's shutdown only.
6. **Optional bounded listing.** `listFiles` lists a tree depth first in
   name order, skipping what git ignores, within entry, byte and time
   bounds; an environment that cannot list returns `not_supported`.

Pi's Node environment implements everything except `listFiles` and the
output `window` (both optional); its watcher chooses native `fs.watch`
or polling.

## What main already has

- **DE32a**: `env/line_scan.py`, the pure streaming `LineScanner` and
  the seven-field `LineScan`, pinned against Pi's scanner over 30000
  observations ([line scan](../durable-line-scan.md)).
- **The open-reader vector** (`tests/durable/test_env_reader_vectors.py`,
  `env-open-reader-v1`): a held Python file object and the scanner give
  Pi's values after the path is replaced. No production reader exists.
- **Native tool seams** (`native/tools/`): `path_utils` (Node's path
  resolution, `file://` rules), `fs_errors` (Node error texts,
  `node_encodable_text` for lone surrogates), `ignore_walk` (gitignore
  walking for `find`/`grep`), `bash_executor` and `bash.py` (process
  groups, temp-file spill of the coding agent), the durable bash launch
  guard (`bash_guard.py`, DE16i).
- **Coding tools without an environment** (DE33a/b): a `ByteSource`
  protocol (`coding_tools/image.py`) that a binary reader must serve.
- Not on main: any `ExecutionEnv`, a tool or prompt input that gets one,
  a watcher, an environment-level shell, a remote adapter.

## Slices

| Slice | Scope | Depends on | Status |
| --- | --- | --- | --- |
| DE32b1 | The environment's types and the local file system: `env/results.py` (`Ok`/`Err`, `get_or_throw`, `FileError`, `ExecutionError` and their codes), `env/types.py` (`FileInfo`, `TextLine`, `DirPage`, the reader protocols and the `FileSystem` protocol; b3 adds `Shell` and `ExecutionEnv`, b5 the watch types, b6 the listing types), `env/decode.py` (Pi's `StreamDecoder`), `env/local.py` `LocalExecutionEnv` with every `FileSystem` method except `watch` and `list_files` (path resolution, text and binary reads, `open_binary_reader` with `info`/`read`/`scan_lines` on DE32a's scanner and `no_follow`, `open_text_line_reader`, `read_text_lines`, writes, append, truncate, flush, rename, `file_info` without following links, `list_dir`, `open_dir_reader` paging, `canonical_path`, `exists`, `create_dir`, `remove`, temp dirs and files, `cleanup`); the conformance case list for files and readers; the open-reader vector through the production reader. | DE32a | Implemented |
| DE32b2 | The environment of a call: a Session option `env` (Pi `HarnessOptions.env`: a builder of `EnvTarget(conversation_id, cwd, read)` that returns an environment or `None`, called off the Session line, may be async), `ToolContext.env` built per call from the conversation's current agent `cwd` (a rerun after recovery builds it again), `require_env`, the prompt input's `env`, a builder that raises answered with a `tool_error` result and reported once as a host-callback failure (`env`); Memory and SQLite, reopen, a SIGKILL cut while a tool reads through the environment, a safe rerun with the environment of the `cwd` at rerun. | DE32b1 | Implemented |
| DE32b3 | The local shell: `exec` of a string (the shell lookup: `shell_path`, `/bin/bash`, `bash` on `PATH`, `sh`; `shell_unavailable`) and of an argv (no shell parsing; empty argv and a missing program are `spawn_error`), `cwd` checked before spawning, `env`/`inherit_env`, one decoder per stream (Pi's `StreamDecoder`), `on_output` with the stream and `callback_error`, timeout validation (finite, positive, at most 2147483.647 s), `timeout` against `aborted`, a signal exit as 128 + n, its own process group per command (a killed command leaves its siblings running), `cleanup` killing every live command, spill past `after_bytes`/`after_lines` with the exact raw bytes, backpressure, the spill of a command that times out or is aborted, a spill that cannot be written failing the call; the conformance exec cases (the local environment delivers everything and ignores `window`, as Pi's Node environment does); a durable cut: SIGKILL while a tool's command runs settles `interrupted` without a second run, and the command's group is gone or reported. | DE32b2 | Implemented |
| DE32b4 | The fake remote environment: a second adapter with its own file-system id, served by a child process over a JSON line protocol (every request, result and error crosses the boundary as data; cancellation is a message), that implements the output `window` (omits what the caller drops, reports `skipped` with Pi's rules), and passes every conformance case of b1 and b3; equal ids share the mutation-queue key, different ids never do (what DE33d keys on); the remote's death answers pending calls with `unknown` errors and no hang; b4 defines no reconnect (a dead remote stays dead). | DE32b3 | Implemented |
| DE32b5 | Watches: `watch(targets, on_change)` on both adapters; the local watcher polls (`mode == "polling"`, Python has no native watcher without a dependency), compares identity, size, mtime and the hash of recent small files, covers missing targets and ancestors, recursive targets with `exclude`, a watched symbolic link's file, replaced and recreated directories; coverage established on return (the watch-before-load race), `overflow` when a scan cannot complete, `failed` past `max_directories` (Pi's watch-limit case), `stop` idempotent and no call after it; b5 adds the remote's reconnect (a restarted server) and reports `overflow` after it. Reload docs: a host watches before it loads its resources. | DE32b3 | Implemented |
| DE32b6 | Bounded listing: `list_files` on both adapters (depth first, byte order of names, `hidden`, `gitignore` inside work trees with the parents' rules and `.git/info/exclude`, `.git` never listed, `exclude` names, `max_entries`/`max_bytes`/`timeout_ms` with `truncated`, symbolic links listed not followed, `not_found`/`not_directory`/`aborted`/`invalid`), reusing `native/tools/ignore_walk.py` where its rules are Pi's, pinned by the conformance cases. | DE32b1 | Implemented |
| DE32b7 | Per-conversation environments and the comparison: Pi example 28 (the builder reads a conversation document; a fork with `fork: "initial"` gets no environment until assigned), a task-owned child conversation's tools get the child's environment, the host selects a conversation's `cwd` through DE31h; the pinned reference phase `env-conformance-v1` (named `env-conformance-suite-v1`, decision 50) (Pi's `createEnvConformance` on `NodeExecutionEnv` and the native cases on both native adapters, case by case); `docs/durable-env.md` final, P33 and the environment cells of P26/P27. | DE32b2–b6, DE31d, DE31h | Implemented |

Order: b1 → b2 → b3. DE33c (read) and DE33d (write, edit) can start once
b1 and b2 have landed; DE33e (bash, powershell) once b3 has. b4, b5 and b6
follow in any order (b4 and b5 after b3, b6 after b1); b7 closes DE32.
Only b7 needs unfinished DE31 parts (DE31d for tool-owned children,
DE31h for host selection); b1–b6 need none. b2 changes the tool call's
context next to DE31d's tool API work: it adds one field and the call that
fills it, in its own module, and lands after DE31d or rebases over it.
Each slice is sized for about one worker run; b3 may split the spill
(b3b) from the rest if review grows it.

### Original DE32 acceptance, by slice

| DE32 / DE32b acceptance | Slice |
| --- | --- |
| Stable fs namespace (file-system id, paths, canonical path) | b1 (local), b4 (remote id) |
| Bounded readers (binary ranges, text lines, directory pages) | b1 |
| Stable-file scanner integration (DE32a's scan on the opened file) | b1 |
| Symlink/path replacement limits documented | b1 (readers, `no_follow`), b5 (watches) |
| Bounded listing | b1 (`open_dir_reader`), b6 (`list_files`) |
| Watch readiness, the watch-before-load race, overflow | b5 |
| Shell argv/string | b3 |
| Cancellation; per-command kill leaves siblings | b3 (local), b4 (remote) |
| Output windows | b4 (an adapter that omits), b3 (local delivers all); the tool side is DE33e/f |
| Spill and recovery lifecycle, cleanup | b3 (spill, cleanup, SIGKILL cut), b4 (remote death) |
| Local temp env and fake remote env conformance | b1, b3 (local), b4 (remote), b5, b6 |
| Env/resource reload docs | b5 (watch before load), b7 (final docs) |
| Reuse native tool filesystem/process seams | b1 (`path_utils`, `fs_errors`), b3 (process groups), b6 (`ignore_walk`) |
| Per-conversation agents and environments (P32 environment half) | b2 (builder per conversation), b7 (example 28, children) |

### Items earlier slices deferred to DE32b

| Deferred item | From | Slice |
| --- | --- | --- |
| Production reader identity (the open-reader vector through a real reader) | [Open reader identity](2026-10-19-durable-execution-evidence.md#open-reader-identity-2026-11-30) | b1 |
| `BinaryReader.scan_lines` on DE32a's scanner | DE32a, [line scan](../durable-line-scan.md) | b1 |
| A byte source for the image rules | DE33a decision 8 | b1 (the reader); DE33c adapts it |
| The environment's write of text with lone surrogates | DE33b decision 17 | b1 (`write_file`, `append_file`) |
| The environment of a tool call (`api.env`) | DE33 overlaps | b2 |
| `env.exec` with window and spill for `bash` | DE33e | b3 (exec), b4 (window) |
| File-system id for the mutation queue | DE33d | b1 (local id), b4 (a second id) |
| Per-conversation environments | DE31 (P32), DE33 | b2, b7 |
| DE16i's bash guard on `env.exec` | DE33e | Done in DE33e (the `env/launch.py` seam, DE33 decision 26); b3 gives `exec` its own process group per command |

### Overlaps

| Area | Other milestone | Who takes what |
| --- | --- | --- |
| Coding tools | DE33c–g | DE32b owns `env/` and every adapter; DE33 never adds an environment method. DE33 tools call `require_env` and the protocol only. |
| Native coding-agent tools | ordinary loop | DE32b does not change `native/tools/`; it imports `path_utils`, `fs_errors`, `ignore_walk` where the rule is Pi's, pinned by a test. |
| Tool API, owned children | DE31d (in progress) | DE31d owns `tool_graph.py`'s foreign-work rule and the tool API's `conversation`; b2 only adds `ToolContext.env` and fills it in its own module. |
| Idle scopes | DE31g (in progress) | Not touched. |
| Conversation selection | DE31h | b7 uses DE31h's host handle to set a conversation's `cwd`; b2 reads the stored agent `cwd` only. |
| Reload | DE23 (done) | b5 adds watches and the docs for watching before loading; the reload rules stay DE23's. |
| Product, RPC, TUI | DE42, DE43 | No DE32b slice changes a product default; the product passes no `env` until a product slice decides. |

## Design decisions

Decided here without an owner question; a later slice that changes one
records why.

1. **Synchronous methods, a cancel event.** Native tools run on worker
   threads (DE33 decision 5), so every environment method is synchronous
   and takes a keyword `cancel: threading.Event | None`, Pi's
   `context.abortSignal`. A set event before the call answers `aborted`
   without side effects; a long operation (a read loop, a scan, a
   directory page, `exec`) checks it between steps, as Pi checks after
   each `await`. Pi's other `Context` fields have no environment use.
2. **Results, not exceptions.** Methods return `Ok(value)` or
   `Err(error)` (frozen dataclasses); `get_or_throw` raises the error.
   This keeps Pi's contract that a remote adapter ships failures as data
   (b4), and the conformance cases port line by line (`error_code`).
   `FileError(code, message, path)` and `ExecutionError(code, message,
   spill_path)` are exceptions too, so `get_or_throw` raises them.
3. **Snake case, Pi's shape.** Names are Pi's in snake case
   (`open_binary_reader`, `scan_lines`, `first_line_end`); option bags are
   keyword arguments (`no_follow=`, `max_lines=`, `recursive=`,
   `force=`); `FileInfo` is `name, path, kind, size, mtime_ms`.
   `scan_lines` returns DE32a's `LineScan` unchanged.
4. **The local id is `local`.** Every `LocalExecutionEnv` shares the id,
   as every Node environment shares `node:local`; ids are compared only
   between native environments.
5. **Paths as Pi's Node environment resolves them.** `~` and `~/` expand
   to the home directory, a `file://` URL becomes its path (a malformed
   one stays a path, so the method does not raise), an absolute path is
   normalized lexically and a relative one is joined to `cwd`. The
   environment does not strip `@` or normalize Unicode spaces: that is the
   tools' `path-utils` (DE33c).
6. **Text as Node decodes and encodes it.** `read_text_file` decodes with
   replacement (Python's `utf-8`/`replace` gives WHATWG's maximal-subpart
   replacement, as DE32a pinned) and keeps a leading U+FEFF, as Node's
   `readFile(…, "utf8")` does. The text line reader uses Pi's
   `StreamDecoder` (one leading mark dropped, chunk splits survive).
   Writing a `str` encodes it as Node's UTF-8 encoder does a JavaScript
   string (`fs_errors.node_encodable_text`: an adjacent surrogate pair is
   one character, a lone surrogate U+FFFD).
7. **Readers hold a descriptor.** `open_binary_reader` opens with
   `O_RDONLY | O_NONBLOCK` (and `O_NOFOLLOW` for `no_follow`; `ELOOP` or
   `EMLINK` is `invalid`), checks `fstat` is a regular file
   (`is_directory`, else `invalid`) and reads with `os.pread`, so every
   call sees the opened file after the path is renamed or replaced. A read
   allocates at most 1 MiB at a time and stops at the end of the file; a
   scan reads 64 KiB chunks into DE32a's scanner. A closed reader answers
   `invalid`; `close` is idempotent. The binary reader is the byte source
   DE33c gives DE33a's image rules (`info().size`, `read`).
8. **Errors from errno.** `ENOENT` → `not_found`, `EACCES`/`EPERM` →
   `permission_denied`, `ENOTDIR` → `not_directory`, `EISDIR` →
   `is_directory`, `EINVAL` → `invalid`, anything else `unknown`, with
   the path the failure names. Messages are the OS text; tools that show
   Node's wording keep using `fs_errors` (DE33).
9. **Conformance cases are a test module.** Pi exports
   `createEnvConformance` for third-party environments; pipy has none, so
   the cases live in `tests/durable/env_conformance.py` as functions over
   an environment factory. They run on the local adapter from the slice
   that adds them (b1, b3, b5, b6) and on the fake remote from b4 on: b4
   runs the file and shell cases, b5 and b6 add the watch and listing
   cases on both adapters. Each case keeps Pi's name.
10. **Own modules, no pin raised.** `scheduler.py` and `session_core.py`
    are not changed by b1, b3–b6; b2 adds the builder in its own module
    and at most a field and a call where the tool context is built. Both
    stay strictly below 2452 lines.
11. **No new dependency.** Watches poll (b5); the shell is `subprocess`
    (b3); the remote is a child Python process over pipes (b4).

## DE32b1 acceptance

`tests/durable/env_conformance.py` (Pi's conformance cases for files and
readers, ported), `tests/durable/test_env_local.py` (the conformance cases
on `LocalExecutionEnv` and the file-system and text-line-reader cases of
Pi `env-node.test.ts`, `env-node-conformance.test.ts` "reads ranges
spanning several internal chunks exactly") and
`tests/durable/test_env_reader_vectors.py` (the vector through the
production reader):

- **Binary reader** ("reads byte ranges of the opened file", "scans lines
  like decoding the whole file", "keeps reading the file it opened after a
  rename", "refuses directories, missing files and aborted opens",
  "follows symlinks unless noFollow refuses the final one", a FIFO opens
  without blocking and is `invalid`): ranges, short reads at and past the
  end, `invalid` for negative, fractional (non-integer) and boolean
  offsets and lengths, `aborted` for a set event, `invalid` after close;
  each scan equals decoding the whole file, a range past the end is empty
  at the end, an empty range is `invalid`. Ranges over several 1 MiB
  chunks are exact.
- **Open-reader identity**: the `env-open-reader-v1` vector gives Pi's
  held and reopened values through `open_binary_reader` (`read` and
  `scan_lines`), not only through a Python file object.
- **Directory reader** ("pages every entry exactly once", "reports the end
  and refuses use after close", "refuses missing paths and files", "skips
  entries removed during enumeration").
- **File system** (Pi `env-node.test.ts` "NodeExecutionEnv filesystem"):
  read, write, list and remove; `~` and `file://` paths; `file_info` of
  files, directories and links without following them; links listed as
  links; `read_text_lines` limits; `not_found` and `exists` false;
  `not_directory` listing a file; append creating parents; rename
  replacing the destination, a missing source named in the error; temp
  dirs and files; `create_dir(recursive=False)` and `remove` options;
  every operation answers `aborted` for a set event without side
  effects; truncate and extend to exact sizes, `invalid` sizes and no
  file created; flush keeping content, `not_found`, `is_directory`; a
  str with lone surrogates and with a split pair written as Node writes
  it; `cleanup` best effort.
- **Text line reader** (Pi "NodeExecutionEnv text line reader"):
  `terminated` and kept carriage returns, an empty file and a lone
  newline, characters split across 64 KiB chunks and lines longer than a
  chunk, a cancelled read that does not consume its bytes, reads after
  close and idempotent close, `not_found` on open.

The fixture manifest of `env-open-reader-v1` is not changed: the vector
file stays byte-identical; only its test grows.

Defaults unchanged: no Session, tool, product or provider change; nothing
imports `env.local` outside the tests.

Without the change every new case fails at import (no `env.results`,
`env.types` or `env.local`).

### DE32b1 decisions (2026-12-08)

12. **Immutable result classes.** `Ok` and `Err` are slotted immutable
    classes, covariant in their value and error, so an
    `Ok[BinaryReader]` is an `Ok[object]`; equality of `Err` is identity
    of the error.
13. **Protocols grow with their slices.** `FileSystem` lists only what
    b1 implements; `watch` (b5), `list_files` (b6) and the `Shell` half
    (b3) are added by the slices that implement them, so the local
    environment satisfies the protocol at every step.
14. **The text line reader opens as Node's `open(path, "r")` does**:
    without `O_NONBLOCK`, so a FIFO waits for a writer there as in Pi;
    only the binary reader refuses non-regular files.
15. **Temporary files** live in the system temporary directory
    (`tempfile.gettempdir()`), a file in its own `tmp-` directory, as
    Node's `os.tmpdir()`; `cleanup` does not remove them (Pi's does not
    either). DE32b3 decides the spill files' lifetime.
16. **A refused `rm`.** Removing a directory without `recursive` is
    `unknown` ("Path is a directory"): Node raises `ERR_FS_EISDIR`, which
    Pi's `toFileError` maps to `unknown`.

## DE32b2 acceptance

`tests/durable/test_env_call.py` over Memory and SQLite (Pi
`harness-tools` "builds the environment per call from the conversation's
cwd…" and "answers a throwing environment with a tool_error result and
reports it once while preparing", `harness-tools-recovery` "reruns a safe
tool with the environment of the conversation's cwd at rerun, and not once
it is deselected", `harness-reports` "…tell them from a failing
environment builder"):

- Each call's environment is built as it executes, from the conversation's
  committed `cwd` then: a first call moves the conversation, the second
  reads through the environment of the new `cwd`; the target carries the
  conversation, the `cwd` and the Session; a sync and an async builder.
- Without `Conversations(env=...)` (and without `Conversations`)
  `context.env` is `None`; `require_env` raises "No execution environment
  is configured", which fails the call like any raise, and the run
  continues.
- A raising builder: the tool does not run, the result is the fixed
  `invocation_exception` error, the tool task ends `failed`; each of the
  two preparations reports one `HostCallbackError` (`callback == "env"`)
  and renders with `env=None`.
- Sections render with the preparation's `PromptInput` (conversation, the
  resolved agent, `env`, `shown`, the Session).
- Reopen: a replay-safe call cut by the Session's close after the
  conversation moved reruns with the environment of the new `cwd`; after
  deselecting the tool's extension it is not rerun and ends interrupted.
- SIGKILL (SQLite, a child process): the kill lands while the call reads
  `note.txt` through a binary reader of its environment and the hook
  blocks after the kill. Two reopens read the same `running` call; after
  the conversation moves, a safe rerun reads through the environment of
  the new `cwd`, an unsafe call ends interrupted without a second run.

Without the change every case fails at import (no `call_env`, no
`PromptInput`). Defaults unchanged: no builder, no environment; the
product passes none.

### DE32b2 decisions (2026-12-08)

17. **One builder, installed by `Conversations`.** The work order's
    "Session option `env`" is DE31h's `Conversations(env=...)`:
    constructing `Conversations` installs the builder on its Session (the
    Session cache, next to the creation hook), and the Session's tool calls
    and generations read it there. There is no second option, so the host
    handle's `env()` and a tool call always agree. A Session without
    `Conversations` builds no environment.
18. **The builder takes the target only.** DE31h's `EnvBuilder` has no
    cancel argument (Pi passes a `Context`); it runs on the scheduler's
    loop, never on the Session line, and an awaitable result is awaited.
    A slow builder delays the call; cancelling the task cancels the await.
19. **A raising builder fails the call with the fixed cause.** As in Pi a
    throw from building the environment is a throw of the call: it ends
    `failed`, its nested calls and task API end unused, and the result is
    an error. pipy stores the fixed `invocation_exception` text, as for
    every raising tool, not the error's message (Pi's `[error] no
    sandbox`). The tool path reports nothing, as in Pi; only a preparation
    reports. Only the builder's own raise is handled so: the committed read
    of the agent `cwd` comes first, outside it, and a Session read that
    fails propagates as any read failure does (review round 1).
20. **The report of a preparation** goes to the `AgentSource` sink, the
    one sink for generation callbacks, as `HostCallbackError(callback,
    error)` with no extension (Pi's `host_error` report with `callback:
    "env"`); the original error is `error` and `__cause__`. A raise after
    the task's cancellation propagates instead.
21. **Sections take the prompt input.** `PromptSection.render` takes Pi's
    `PromptInput` (`conversation_id`, `agent`, `env`, `shown`, `read`);
    zero-argument renders are gone, without a shim (no-deprecation
    policy). Pi's `Context` argument has no native use. Every render of a
    preparation gets the same input; the environment is built once per
    preparation (each `prepare_agent` call), after the agent resolves.
22. **`env` on the tool context.** The field is
    `DurableToolContext.env` (the native `ToolContext` in `native/tools/`
    stays unchanged, as the overlaps say); `require_env(context)`
    reads it from any context. It is typed `FileSystem` until DE32b3 adds
    `ExecutionEnv`; nothing checks what the builder returns, as in Pi.

## DE32b3 acceptance

`tests/durable/env_conformance.py` (Pi's exec cases: "argv exec passes
arguments to the program without shell parsing", "exec reports the stream
of every chunk in both forms", "argv exec honors cwd and exit codes",
"argv exec reports missing programs and empty argv as spawn errors",
"windowed exec keeps the exact tail and counts what it skips", "argv exec
distinguishes timeout from abort"; they run in `test_env_local.py`),
`tests/durable/test_env_shell.py` (Pi `env-node.test.ts` "NodeExecutionEnv
shell" without the Windows cases, `env-node-spill.test.ts` with slow spill
writes, and the native rules) and `tests/durable/test_env_exec_call.py`:

- **Shell** (Pi "NodeExecutionEnv shell"): cwd and `env` overrides, the
  three `shell_env` override cases, `inherit_env=False`, `cleanup` ending a
  running command (exit 137), both streams, UTF-8 split across process
  chunks (no partial character emitted), a missing working directory,
  non-zero exits as results, signal exits as 128 + n, `timeout` with
  `timeout:<seconds>`, invalid timeouts (0, negative, NaN, ±infinity,
  2147484, 10**400, a bool, a string) before spawning, the largest accepted,
  `callback_error` (and that it kills the command and delivers nothing
  more), `shell_unavailable` and `spawn_error`, a NUL byte in an argv,
  pre-set and later `cancel`, a relative `cwd`, `window` ignored.
- **Shell lookup**: `shell_path`, `/bin/bash`, `bash` on `PATH` (only if it
  exists), `sh`.
- **Process groups**: aborting one command kills its background
  descendant while a sibling command and its descendant keep running and
  finish; a timeout kills descendants; `cleanup` kills every live command
  and its group, twice is harmless, and the environment still runs
  commands after it; a descendant holding stdout open does not hold the
  call past the grace period.
- **Spill**: none below the thresholds (no file created), exact raw bytes
  with the decoded text streamed, the spill of a timed-out and of an
  aborted command, a spill path that cannot be opened and a temp file that
  cannot be created fail the call (`unknown`) and kill the command, a
  write that fails fails the call with the OS text, 500 000 bytes
  complete, 15 000 lines streamed and spilled, a partial last line
  counted; Pi's backpressure case (each spill write slower than the grace
  period, a descendant writing after the shell exited) keeps every byte.
- **Durable cuts** (`test_env_exec_call.py`): a Session close while a
  tool's command runs (Memory and SQLite) aborts `exec`, kills the group;
  after the reopen the unsafe call ends interrupted, the command ran once.
  A SIGKILL of the host while the command runs (SQLite, child process,
  the output callback blocks after the kill): two reopens read the same
  `running` call, the call then settles interrupted without a second run;
  a writing command's group is gone (SIGPIPE), a silent one is still alive
  (the test kills it by its exact group id).
- **Without `os.waitid`** (the attribute removed): exits, signal exits,
  both streams, a timeout killing a descendant and `cleanup` still work,
  and no group is left tracked.
- **A stopped command with a writing descendant the kill misses** (no
  `os.waitid` and a writer left behind by the exited shell; with
  `os.waitid` a writer that left the group): a timeout and a cancel both
  settle the call within seconds.

Without the change the shell and local tests fail at import (no
`env.local_shell`, no `exec`) and the durable cuts fail (`exec` missing:
the tool raises, the host is never killed). Defaults unchanged: the
product passes no environment.

### DE32b3 decisions (2026-12-08)

23. **The output callback takes `(text, info)`.** Pi's `Context` argument
    has no native use (decision 1). It runs on the calling thread; after it
    raises, nothing more is delivered, the command's group is killed and
    the call is `callback_error` with the exception's text (`__cause__`
    is the exception), ahead of `timeout`/`aborted`, as in Pi.
24. **Exits are observed without reaping.** The reading loop checks the
    leader with `waitid(…, WNOWAIT)`, so its id stays reserved while the
    loop may still signal the group; the group is forgotten before the
    leader is reaped, and `cleanup` signals only groups not yet forgotten.
    No group id is signalled after the system could reuse it. A command
    `cleanup` kills returns its exit code (137), not `aborted`, as in Pi.
    Where Python has no `os.waitid` (macOS before 3.13, review round 1)
    the loop reaps the leader as it sees the exit and forgets its group in
    the same locked step; a timeout, abort or `cleanup` after the exit then
    no longer kills a descendant that keeps the pipes open (it is not
    killed on a normal exit either), and `cleanup` no longer reaches that
    call. Once a timeout, an abort or a callback error stopped a command
    whose shell has exited, output no longer extends the grace period, so
    a writing descendant the kill did not reach (the group already
    forgotten, or one that left the group with `setsid`) cannot hold the
    call (review round 2).
25. **Spill files belong to the caller.** A spill is `pi-output-<uuid>.log`
    in its own `tmp-` directory (the environment's `create_temp_file`, so
    an adapter decides where); neither the call nor `cleanup` removes it,
    because the tool that names it to the model needs it after the call
    (this settles decision 15's open lifetime). The prefix is Pi's, so
    DE33e's comparison sees the same names.
26. **Backpressure is synchronous.** Spill writes run on the reading
    thread: while one is slow nothing is read, the pipe fills and holds
    the command back (Pi pauses its streams instead). The post-exit grace
    period of 0.1 s is reset by every chunk after the write it causes, so
    it counts only time spent waiting for output (Pi's "spill is draining"
    extension).
27. **A spill that cannot be kept fails the call.** A refused
    `create_temp_file`, a path that cannot be opened, a failed write or
    close are `unknown` "Failed to preserve complete shell output: <OS
    text>" and kill the command; a timeout or abort still wins, with no
    `spill_path` when none was created.
28. **Messages are Python's.** `spawn_error` carries the OS text
    (`strerror`) where Node says `spawn <program> ENOENT`; codes and the
    messages Pi spells out (timeouts, working directory, empty argv,
    custom shell, spill) are Pi's. Timeouts print as JavaScript prints a
    number in a template (`timeout:1`, `timeout:0.01`).
29. **A dead host's command is gone or left to DE33e.** No portable POSIX
    call kills a process group when its parent dies, and Pi's detached
    group survives too. b3 records nothing durable about a command: a
    command that writes after the host died ends with SIGPIPE, a silent one
    keeps running. Recording the group so a reopened host can report it is
    the durable `bash` tool's launch guard (DE16i), which DE33e carries to
    `env.exec`; b3 does not add a second record. (DE33e: a silent command
    that outlives its host now keeps the store from reopening and the
    refusal names it; DE33 decision 26.)
30. **The context types widen.** `DurableToolContext.env`,
    `PromptInput.env` and `require_env` are typed `ExecutionEnv` (the
    file system and the shell), closing decision 22's interim
    `FileSystem`.

### DE32b3 review (2026-12-08)

Opus 5.5 high, three rounds. Round 1: no fallback for Python without
`os.waitid` (fixed: reap under the group lock) and a huge integer timeout
raising (fixed). Round 2: in that fallback a stopped command could be held
open by a writing descendant (fixed for both paths: a stop ends the grace
extension). Round 3: the new test's writer forked `sleep`, so under load
its gaps could pass the grace period (fixed: a writer that does not fork,
and a teardown that tolerates the writer's SIGPIPE). The loop stopped at
its round limit; the round-3 fix is test-only and was not re-reviewed.

## DE32b4 acceptance

`tests/durable/test_env_output_window.py` (Pi's `skipped` rules on the
pure window buffer), `tests/durable/test_env_remote.py` (every conformance
case of b1 and b3 on the fake remote, and the remote's own rules) and
`tests/durable/test_env_remote_call.py` (durable calls through it):

- **Window rules**: output that fits arrives unchanged, stream by stream;
  an omission keeps the shortest suffix that is more than the window by a
  byte or a line, reports `bytes`, `newlines` and `ends_with_newline` of
  the omitted decoded text (U+FFFD three bytes, no character split),
  spans both streams and names the last one, accumulates until the next
  sample while the buffer holds no more than the window plus one
  character; zero limits keep one character; random output reassembles
  exactly; invalid windows are named.
- **Remote**: the conformance cases (files, readers, symlinks, exec,
  windowed exec, timeout against abort); ids (one remote shares one id
  with all its environments, another remote has another, neither is
  `local`, the `fs_id` option; equal ids with the same canonical path give
  one mutation key, the same host path under the local id another);
  errors with codes, messages and paths, values (bytes, lone surrogates,
  `FileInfo`, `LineScan`) unchanged; readers held by the remote; a set
  event before a call without side effects; invalid timeouts and windows
  before spawning; a cancel message that kills one command's group while
  a sibling runs, also for a command that prints without pause; `cleanup` of one environment leaving another's command
  running; `callback_error` killing the command; spill files in the
  remote, also on a timeout; without a window every chunk; with a window
  a 20 000-line burst omitted to the tail with exact counts; pacing by
  sample size.
- **Death**: a SIGKILL of the remote answers a pending `exec` and a read
  blocked on a FIFO with `unknown` within seconds, later calls and
  readers too, nothing reconnects, the dead remote's command outlives it;
  `close` kills the remote's commands.
- **Durable cuts** (`test_env_remote_call.py`): Memory and SQLite, a
  Session close while a tool's remote command runs sends the cancel, the
  group is killed, after the reopen the unsafe call ends interrupted and
  the command ran once; the remote dying while a tool's command runs ends
  the call with the tool's result for `unknown` and the run goes on.
  SQLite in a child process, the host SIGKILLed while its remote command
  runs (the output callback blocks after the kill): the remote kills the
  silent command and exits, two reopens read the same `running` call,
  which settles interrupted without a second run.

Without the change every new case fails at import (no `env.remote`, no
`env.output_window`). Defaults unchanged: nothing outside the tests
starts a remote; the product passes no environment.

### DE32b4 decisions (2026-12-08)

31. **One child process, one connection.** `FakeRemote.start()` runs
    `python -m pipy_harness.native.durable.env.remote_server` with pipes;
    the server serves this host through `LocalExecutionEnv`s, one per
    `remote.env(...)`, and runs each call on its own thread. Values JSON
    lacks are tagged lists (`remote_wire`). There is no flow control
    beyond the pipe: without a window a slow `on_output` queues output in
    the client.
32. **The id names the remote.** `fake-remote:<uuid>` per started remote
    (or `fs_id`), shared by all its environments. The remote sees this
    host's files under another id on purpose: it stands for another host,
    so a mutation queue must not merge its files with local ones. The
    mutation key itself stays DE33d's; b4 pins the ids and canonical paths
    it will key on.
33. **Cancellation crosses as data.** A `cancel` already set travels with
    the call (the remote's local environment answers, so `aborted` names
    the same path); one set while waiting sends a single `cancel` message.
    `exec` answers a set `cancel`, an invalid timeout or window before
    sending anything, so nothing is spawned.
34. **Sampling.** With a window the remote sends the first sample when
    output arrives, each later one after `min_interval_ms` or the previous
    sample's bytes at `bytes_per_second`, whichever is longer, and the last
    one as soon as the command ends (before the result). Between samples
    it trims eagerly to the shortest suffix past the window, so memory is
    bounded by the window, not by the output.
35. **An invalid window is `unknown`.** Pi's interface defines no window
    validation and no `invalid` execution code; the remote refuses
    negative or fractional limits, a negative or non-finite interval and a
    rate that is not positive with `unknown`, "Invalid output window: …".
36. **Death answers, nothing reconnects.** When the server's output ends
    every pending call answers `unknown` ("The remote environment is
    gone"; a `FileError` for file calls, an `ExecutionError` for `exec`),
    and every later call at once. A remote that was killed leaves its
    commands running, as a killed host does. When its input ends (`close`,
    or the client host died) the server kills its commands, waits up to a
    second for running calls and exits: a host's SIGKILL takes its remote
    commands with it. Reconnecting is b5's.
37. **Callbacks and readers stay on the client's side of the rule.** A
    raising `on_output` sends a cancel, receives nothing more and wins
    over every other outcome, the remote's death included (Pi's order).
    Readers are handles in the remote; a closed reader answers `invalid`
    locally, after `aborted` for a set event, as the local readers order
    them.
38. **No durable record.** A remote's death is an error result of the
    call, not an interruption: the tool decides what to tell the model.
    b4 adds nothing to the Session; DE33e's launch guard covers commands.

### DE32b4 review (2026-12-08)

Opus 5.5 high, two rounds. Round 1: a call checked its cancel event only
when no message arrived for a poll interval, so a command printing without
pause was never cancelled (fixed: checked on every wake, with a test that
cancels such a command); the server's exit raised on a client that was
already gone (fixed). Not taken: trimming the window buffer walks up to
the window's size in Python per push (memory is bounded, CPU per chunk is
O(window); fine for a test adapter, a later slice may compute the cut in
bulk). Round 2: clean.

## DE32b5 acceptance

`tests/durable/env_conformance.py` (Pi's nine watch cases: "watch reports
a missing file's creation, changes, replacement and removal", "…a missing
target whose ancestors are created", "watch follows directories created
together with their contents", "watch keeps watching a path whose parent is
renamed and recreated", "watch skips excluded entries and reports a rename
out of them", "watch keeps recursive coverage where a non-recursive target
overlaps", "watch follows a directory replaced at the same path", "watch
stops reporting once stopped" and, with symbolic links, "watch reports
changes to the file a watched symbolic link points to"; they run in
`test_env_local.py` and `test_env_remote.py`),
`tests/durable/test_env_watch.py` (both adapters unless noted) and
`tests/durable/test_env_watch_host.py`:

- **Limits** (Pi "NodeExecutionEnv watch limits"): a tree over
  `max_directories` is refused `invalid`; a tree that grows past it reports
  `failed` (`invalid`) and nothing after it. The defaults are Pi's (2000 ms,
  10 000 directories); the mode is `polling`.
- **The watch-before-load race**: a same-size write right after `watch`
  returns is reported (15 rounds); a host that watches, reads a file and
  sees it edited during the load gets the change. A recent small file whose
  content changes with inode, size and modification time restored is
  reported (the hash); a file that ages out of the hash window is not
  reported again, and such an edit seen only after the window still is.
  Both scan themselves on a fake wall clock (`local_watch._now_ms`) and
  assert the file was hashed while recent; until 2026-12-09 they polled
  every 50 or 800 ms against a 300 ms window, so on a loaded machine a
  poll inside `write_file` (truncated, not yet written) reported a second
  change, and a slow `watch` could skip the hash entirely.
- **Reports**: an ancestor renamed away reports the target below it, not
  itself; paths are sorted.
- **Overflow** (local): listing fails with `EMFILE` for several polls →
  one `overflow`, no `failed`; once scans complete, the change made
  meanwhile is reported; a later failure is a new `overflow`.
- **Permission** (local): a watched directory that cannot be read is
  refused `permission_denied`, and one that becomes unreadable reports
  `failed` (`permission_denied`).
- **Stop and callbacks**: a set `cancel` answers `aborted` and starts no
  thread; a raising callback keeps watching; `stop` waits for a running
  callback and no call starts after it; a callback may stop its own
  watcher.
- **Remote**: changes cross the boundary, `stop` stops the remote's watch;
  a dead remote answers `watch` with `unknown`; `reconnect` refuses a live
  remote and a closed one, starts a new server with the same id, and every
  watch not stopped reports `overflow` and then later changes, while a
  reader of the dead server answers `unknown` and a new one works; a
  stopped watcher is not established again; a watch that cannot be
  established again (its directory unreadable) reports `failed`.
- **Host, Memory and SQLite, reopen** (`test_env_watch_host.py`): a host
  builds its conversation's environment through `Conversations(env=...)`,
  watches `skills` before loading `SKILL.md` into an extension section, an
  edit during the load is reported and the host reinstalls the extension;
  after the host stops watching and the Session reopens, an edit made while
  closed is loaded by the new host (which watches first) and a later edit
  is reported, while the stopped watcher gets nothing.

No SIGKILL cut: watches store nothing durable (decision 43), so a killed
host leaves nothing to recover; the next host watches before it loads.

Without the change every new case fails at import (no `FileChange` in
`env.types`, no `env.local_watch`), shown on the baseline 2ef531d4. Defaults unchanged: nothing outside the tests
watches; the product passes no environment.

### DE32b5 decisions (2026-12-08)

39. **Polling, Pi's snapshot rules.** The local watcher is Pi's
    `NodeFileWatcher` in `polling` mode, scan for scan: ancestors by
    identity, the target followed, entries below it by kind, identity,
    size, modification time (nanoseconds) and the SHA-256 of a file of at
    most 256 KiB modified in the last 5 s; directories by identity only.
    One daemon thread per watcher sleeps `poll_interval_ms` between scans
    (after a scan, as Pi's timer). There is no `mode` option and no native
    mode (decision 11). One deviation (review rounds 1 and 2): a file that ages
    out of the 5 s window with unchanged metadata is hashed once more and
    compared with its last hash, so it is not reported a second time (Pi's
    `sameEntry` reports it, hash against none) and an edit that kept its
    metadata is still reported when the next poll comes after the window.
40. **Changes are dataclasses tagged by `kind`.** `PathsChange(paths)`,
    `OverflowChange()` and `FailedChange(error)`, union `FileChange`;
    `WatchTarget(path, recursive=False, exclude=WatchExclude(hidden,
    names))`. `on_change` runs on the watcher's thread (the remote's: a
    client thread per watcher), one call at a time; `stop()` takes no
    `cancel` (Pi ignores its `Context`), returns once no call can start and
    does not wait for itself when called from the callback.
41. **`overflow` for a scan that cannot complete.** Pi fails the watcher
    for any scan error other than a skipped entry; native keeps Pi's
    `failed` for the directory limit and for a denied target, but an
    `OSError` that only makes one scan incomplete (`EMFILE`, `EIO`, …)
    keeps the last complete snapshot and reports one `overflow` until a
    scan completes again, because a polling watcher can simply try again.
    An unexpected exception is `failed` (`invalid`), as in Pi.
42. **Reconnect is explicit.** `FakeRemote.reconnect()` starts a new
    server (the same id and environments) after the old one died; nothing
    reconnects by itself, so b4's death rules hold until the host decides.
    Watches are keyed by the client (`w<n>`), established again in order,
    and each then reports `overflow` (Pi: "lost events, reconnect"); a
    watch that cannot be established again reports `failed`. Readers carry
    the server that opened them and answer `unknown` after a reconnect, so
    a handle never reaches another server's reader. A watch of a remote
    that died and was not reconnected stays silent: the host learns of the
    death from its calls.
43. **Watches are host state.** Nothing about a watch is stored; a Session
    does not stop a host's watchers. A reopened host watches again before
    it loads (`docs/durable-reload.md`).

### DE32b5 review (2026-12-08)

Opus 5.5 high. Round 1: a file that aged out of the hash window was
reported once more (fixed: decision 39's deviation, with a test); a watch
opened while a reconnect ran could leave a watch polling on the new server
(fixed: `watch` registers and establishes under the reconnect lock).
Round 2: the round-1 fix compared hashes only when both snapshots had one,
so an edit that kept the metadata and was first scanned after the window
was missed (fixed: hash once more when the file ages out, with a test). Round 3:
clean.


## DE32b6 acceptance

`tests/durable/env_conformance.py` (Pi's listing cases, `list_cases`:
"listFiles lists files and directories depth first in name order", "…skips
what git ignores in work trees, .git, and excluded names", "…stops at its
bounds and reports truncated", "…fails on missing directories, files, and
aborts", "…lists symbolic links without following them") and
`tests/durable/test_env_list_files.py`, which runs them on both adapters
with the native rules (Pi's daemon tests `list.rs` and `remote.test.ts`
"cancels a listing in the daemon"):

- **Values and options**: a `FileListing` of `FileListEntry` values; each
  bound `invalid` for -1, 1.5, 2.0, NaN, infinity, 2**53, a bool and a
  string, before a set `cancel`, naming the listed directory; 2**53 − 1
  and `None` accepted; `exclude` that is a string or holds a non-string
  `invalid`; Pi's defaults and the 16 MiB − 64 KiB cap; `max_bytes` counts
  UTF-8 bytes of the path; a zero timeout truncates before the first
  entry (an empty directory is not truncated); a timeout ends a listing
  between entries.
- **Order, kinds, names**: byte order of siblings; FIFOs not listed; a
  name that is not UTF-8 replaced and counted so (not on APFS, which
  refuses such names); an unreadable directory listed without entries,
  and an unreadable listed directory empty; a link is its own kind (`out/`
  does not ignore a link named `out`), a link to a file is
  `not_directory`, a dangling one `not_found`.
- **Skipped names**: `exclude` at any depth, never the listed directory;
  `hidden=False` below the listed directory only, and a `!` rule
  re-including a hidden name; `.git` as a directory and as a file, with
  and without `gitignore`.
- **What git ignores**: rules above a repository root do not apply (also
  at a nested repository); a nested repository's `info/exclude`; a linked
  worktree's common `info/exclude`; an ignored directory skipped with its
  entries and listed directly with what its rules leave; the deepest
  rule wins and anchored lines stay in their directory; `gitignore=False`
  applies no rule; the global excludes file only inside a work tree,
  below a `.gitignore` re-include, rooted at the listed directory.
- **Cancellation**: a cancel during the local walk answers `aborted`
  (checked before every entry); on the remote a set cancel crosses with
  the call, and a 10 100-entry tree lists in full and truncates at 5 000.
- **Durable call**: a tool lists through its call's environment (local and
  fake remote) on Memory and SQLite; the listing honours `.gitignore`,
  `.git` and `exclude` in the stored result.

Without the change every case fails at import (no `env.list_files`),
shown on the baseline 2f41b802.
Defaults unchanged: nothing in the product lists; no Session, scheduler
or tool change.

### DE32b6 decisions (2026-12-08)

44. **The walk is the pi-env daemon's.** Pi's `NodeExecutionEnv` has no
    `listFiles`; Pi's environments list through the pi-env daemon
    (`packages/env/daemon/src/list.rs`, the `ignore` crate's walk:
    `hidden(!hidden)`, `ignore(false)`, `parents`, `git_ignore`,
    `git_exclude` and `git_global` as `gitignore`, `require_git(true)`, no
    link following, `current_dir(root)`, byte-ordered names, `.git` and
    `exclude` as an entry filter), with the option checks of its client
    (`packages/env/src/list-files.ts`). `env/list_files.py` ports that walk
    and those checks; the conformance cases and the daemon's own tests pin
    it.
45. **Every native adapter lists.** Pi's `listFiles` is optional; the
    native `FileSystem` protocol declares `list_files` and both adapters
    implement it, so no native environment answers `not_supported` (Pi's
    answer of a daemon released before `listFiles`). The listing types
    `FileListEntry(path, kind)` and `FileListing(entries, truncated)` live
    in `env/types.py` (decision 13); the walk is its own module, and the
    adapters' shared files gain only the method and its wire tag
    (`$listing`).
46. **Options as keywords, checked first.** `hidden`, `gitignore`,
    `exclude`, `max_entries`, `max_bytes`, `timeout_ms` (`None` is Pi's
    absent option). A bound is an `int` from 0 to 2**53 − 1 (not a bool,
    not a float, also not an integral one, as b1's reader offsets);
    `exclude` is a list or tuple of `str`; only `False` turns `hidden` or
    `gitignore` off (the daemon reads anything else as the default).
    Invalid options are `invalid` ("<key> must be a non-negative safe
    integer", "exclude must be a list of names") before `cancel` is
    checked, as in Pi's client; the remote's client checks them before it
    sends the call (decision 33).
47. **Rules from `ignore_walk`, not its walk.** The lines compile with
    `compile_gitignore_line` and the global file is found with
    `global_excludes_path` (the same crate as rg and fd); a linked
    worktree's `info/exclude` is found with its `_common_git_dir`.
    `WalkIgnore` is not reused: it applies `.ignore` and tool files and
    fd's `--no-require-git` mode, which the daemon turns off. The parents'
    rules come from the canonical path of the listed directory (the crate
    canonicalizes in `add_parents`); the global file is rooted at the
    listed directory; a hidden name is checked only when no rule decided
    (the crate's `matched_dir_entry`), so a `!` line re-includes it.
48. **Errors and the root.** The listed path is resolved as every path
    (decision 5) and followed (`stat`), so a link to a directory lists
    the directory; its `OSError` maps by errno (decision 8), a root that
    is not a directory is `not_directory` with the OS text. A root that
    cannot be read lists empty, as the daemon skips the walk's errors.
    Every error names the resolved listed directory.
49. **Time and cancellation per entry.** The monotonic clock is read when
    the walk starts and before each entry is added; the listing is
    truncated when more time than `timeout_ms` has passed (the daemon's
    `elapsed > timeout`). `cancel` is checked before every entry, as the
    daemon checks its abort flag per walk item; the remote's cancel
    message sets the same event in the remote.


### DE32b6 review (2026-12-08)

Opus 5.5 high, one round: clean. The slice was rebuilt on DE32b5 from an
earlier cancelled run's draft; its decisions were renumbered 44–49.


## DE32b7 acceptance

`tests/durable/test_env_per_conversation.py` (Pi example
`28-sandbox-per-conversation.ts`, Memory and SQLite, each with a reopen),
`tests/durable/test_env_conformance_comparison.py` and
`tests/durable/test_env_conformance_phase.py` (phase
`env-conformance-suite-v1`, `scripts/durable_env_conformance_comparison.py`):

- **Example 28**: Alice's and Bob's conversations get a sandbox in an
  `app.sandbox` conversation document (`fork: "initial"`) set by their
  creating commit's `init`; an async builder reads it with
  `target.read.asnapshot` and returns a `LocalExecutionEnv` there, `None`
  without one. The coding tools' `write` lands in each conversation's own
  sandbox; after a reopen the builder reads the committed sandbox again.
- **A fork**: a fork of Alice's conversation has no sandbox, so `aenv()`
  is `None` and its `write` fails cleanly with Pi's
  `No execution environment is configured` (`tool_error`), writing
  nothing; once the app assigns a sandbox in its own commit the fork's
  tools run there, also after a reopen, and Alice's sandbox is untouched.
- **Host selection**: DE31h's `configure` moves a conversation's agent
  `cwd`; the next call's environment is built there and `env()` agrees,
  also after a reopen.
- **A task-owned child**: DE31e's `subagent` call creates a child whose
  `write` runs with the environment built for the child conversation (a
  builder with one sandbox per conversation), the parent's own `write`
  with the parent's; the target names the child with the `cwd` it copied
  from the parent; after a reopen `env()` of the child selects the child's.
- **The comparison**: Pi's inventory (29 cases with symbolic links and
  listing on, in Pi's order) equals the native case names; Pi registers the
  24 non-listing cases for `NodeExecutionEnv` and passes each with the
  default watcher and polling every 100 ms; every native case passes on
  `LocalExecutionEnv` and on the fake remote, compared case by case with
  Pi's outcome (declared differences in decision 51). The phase script
  refuses a changed closure, an unverified reference, runtime drift and
  invalid output; a failed case and a reordered inventory are mismatches.

Without the change the comparison and phase tests fail (no capture, no
manifest). The per-conversation cases pass on the runtime as it is
(decision 53); a mutant that builds every call's environment for the
first conversation fails all eight. Defaults unchanged: the product passes
no environment.

### DE32b7 decisions (2026-12-08)

50. **The phase is named `env-conformance-suite-v1`.** `env-conformance-v1`
    already names DE01b2's baseline trace case (two exported Node
    scenarios in `tests/fixtures/durable/manifest.json` and
    `coverage.json`); a phase with the same name would make the reference
    docs and the coverage index ambiguous. The phase has its own manifest,
    as `tool-search-v1` and `coding-tools-v1` do.
51. **What the phase compares.** The capture runs Pi's
    `createEnvConformance` outside Vitest with Vitest's `expect` through
    Pi's `createExpectAssertions` (the adapter `registerEnvConformance`
    uses): the inventory with `symlinks` and `listFiles` on, and the two
    POSIX registrations of `env-node-conformance.test.ts`. The native
    module runs every native case on both adapters and compares each with
    Pi's outcome. Declared: the listing cases have no Node outcome
    (`NodeExecutionEnv` has no `listFiles`; native adapters list,
    decision 45), so their Pi side is the inventory and the pinned source;
    native watches only poll (decision 39), so a watch case is compared
    with both Pi registrations; a native step waits `WATCH_WAIT` where Pi
    waits three seconds. The per-adapter conformance runs of b1–b6 stay:
    they take seconds and keep each adapter's module self-contained.
52. **Example 28's turns carry their tool authority.** A host input
    advertises no tools (DE31 decisions 11 and 60), so the port places each
    turn with a seed that authorizes the installed coding tools, as DE31's
    tests do. Pi offers a host input the agent's tools; that difference is
    DE31's open point (decision 60), not an environment rule.
53. **No runtime change.** Per-conversation environments compose from
    b2 (each call builds for its task's conversation and that
    conversation's committed agent `cwd`), DE31d/e (a child's tool tasks
    belong to the child conversation) and DE31h (`configure`, `env()`). A
    task-owned child copies its parent's agent, `cwd` included, so a host
    that wants a sandbox per child selects it by conversation (example
    28's document, or a builder keyed by `conversation_id`), as the test
    does.
54. **No SIGKILL cut.** b7 stores nothing of its own: a sandbox is an app
    document committed like any other, and selection reads committed
    state. The crash paths are b2's (a call cut while it reads through its
    environment, rerun with the environment of the `cwd` at rerun), DE31e's
    (cuts inside the child) and DE31h's (cuts at host commits).
55. **The pinned runtime.** The reference ran with Node v26.13.0 and npm
    11.20.0 from the official `node-v26.13.0-darwin-arm64.tar.gz` (SHA-256
    `d38bd5e5a2ddce6bbb5ce45e46e208337da4d51fffe611e567fd32073d6439f6`,
    checked against nodejs.org's `SHASUMS256.txt`), unpacked in the
    worker's folder and first on `PATH`, nothing installed globally;
    the host's own Node (v26.14.0) was not used.

### DE32b7 review (2026-12-08)

Opus 5.5 high, one round: clean. The reviewer's own pytest run was
refused by its sandbox; the new files ran five times and `tests/durable`
once in the worker's checks.
