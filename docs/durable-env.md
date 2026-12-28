# Durable execution environments

Pi durable never touches files or processes itself: a host gives each
conversation an `ExecutionEnv`, and tools reach files and commands only
through it. `pipy_harness.native.durable.env` ports that interface from Pi
durable 1.5.0 (`src/env/`), slice by slice
([work order](specs/2026-12-08-durable-de32b-slices.md)). A host that
passes `Conversations(env=...)` gives every tool call and prompt input of
that Session an environment (DE32b2); without one nothing changes, and the
product passes none. The environment a call gets is an `ExecutionEnv`:
the file system and the shell (DE32b3); its file system can watch paths
(DE32b5) and list trees (DE32b6). Each conversation can have its own
environment (DE32b7), and Pi's conformance cases pass on both native
adapters case by case against Pi's Node environment (DE32b7).

| Slice | What it adds | Status |
| --- | --- | --- |
| DE32a | The pure line scanner `env/line_scan.py` ([line scan](durable-line-scan.md)) | Landed |
| DE32b1 | The types and the local file system: results and errors, readers on the scanner | Implemented |
| DE32b2 | The environment of a call: the Session's `env` builder, `ToolContext.env`, `PromptInput.env` | Implemented |
| DE32b3 | The local shell: `exec`, cancellation, spill, cleanup | Implemented |
| DE32b4 | The fake remote environment and output windows | Implemented |
| DE32b5 | Watches on both adapters, the remote's reconnect, watching before loading | Implemented |
| DE32b6 | Bounded listing (`list_files`) on both adapters | Implemented |
| DE32b7 | Per-conversation environments and the pinned comparison | Implemented |

## Calling an environment

Every method is synchronous (native tools run on worker threads) and takes
a keyword `cancel`, a `threading.Event`: an event set before the call
answers `aborted` without side effects, and long operations (reads, scans,
directory pages) check it between steps.

Methods do not raise for expected failures. They return `Ok(value)` or
`Err(error)` from `env.results`; `get_or_throw(result)` gives the value or
raises the error. `FileError.code` is one of `aborted`, `not_found`,
`permission_denied`, `not_directory`, `is_directory`, `invalid`,
`not_supported`, `unknown`, with the `path` the failure names (the
source of a failed rename). Codes come from errno as in Pi's
`toFileError`; messages are the operating system's text.

```python
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.env.results import get_or_throw

env = LocalExecutionEnv(cwd="/work/project")
reader = get_or_throw(env.open_binary_reader("src/app.py"))
try:
    scan = get_or_throw(reader.scan_lines(10, 20))
    text = get_or_throw(reader.read(scan.start, scan.end - scan.start))
finally:
    reader.close()
```

## The environment of a call (DE32b2)

Pi's `HarnessOptions.env` is the builder `Conversations(env=...)` takes
(DE31h): a callable that gets an `EnvTarget(conversation_id, cwd, read)`
and returns an environment or `None`, or an awaitable of one. `cwd` is the
conversation's committed agent `cwd` (`None` when unset) and `read` the
Session. `Conversations` installs the builder on its Session, so the
Session's tool calls and generations use the same one;
`conversation.env()` calls it from the host.

```python
from pipy_harness.native.durable.call_env import require_env
from pipy_harness.native.durable.conversations import Conversations
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.env.results import get_or_throw

Conversations(session, env=lambda target: LocalExecutionEnv(cwd=target.cwd or "/"))


class Read:
    def invoke(self, request, context):
        env = require_env(context)  # raises without a builder
        text = get_or_throw(env.read_text_file(request.arguments["path"]))
        ...
```

- **Tool calls.** `DurableToolContext.env` is built when the call
  executes, from the conversation's `cwd` at that moment, so a later call
  sees a `cwd` an earlier one committed, and a replay-safe rerun after
  recovery gets the environment of the `cwd` at rerun (a call whose tool
  the agent no longer offers is not rerun and ends interrupted, as
  before). `require_env(context)` returns it or raises "No execution
  environment is configured".
- **A builder that raises** fails the call as a raising tool does: the tool
  does not run, the result is the fixed `tool_error` text
  `Tool failed (invocation_exception).` and the tool task ends `failed`.
  Pi puts the error's text in the result; pipy keeps its fixed cause, as
  for every raising tool.
- **Prompt inputs.** A section renders with a `PromptInput`
  (`conversation_id`, the resolved `agent`, `env`, the `shown` sections and
  `read`): `PromptSection(key, render)` calls `await render(input)`. Each
  preparation builds the environment once, before its sections render; a
  builder that raises is reported to the Session's `on_report` as a
  `host_error` with `callback == "env"`, the generation task and the
  builder's own exception as `error` ([reports](durable-reports.md), DE39b)
  and the sections render with `env=None`.
- The builder runs on the scheduler's event loop, never on the Session
  line. It has no cancel argument: a slow builder delays the call.

## One environment per conversation (DE32b7)

The builder gets the conversation of each call, so a host can give every
conversation its own environment (Pi example 28). It may read committed
state through `target.read`, the Session: here each conversation records
its sandbox in a document of its own, set by the commit that creates it.

```python
from pipy_harness.native.durable.documents import define_doc

# fork="initial": a fork starts without a sandbox until the app assigns one.
SANDBOX = define_doc(
    "app.sandbox", 1, "conversation", lambda: {}, "latest", "initial",
    checkpoint_when=lambda *_: False,
)


async def sandboxed(target):
    found = await target.read.asnapshot(SANDBOX, conversation_id=target.conversation_id)
    path = None if found is None else found.value.thaw().get("path")
    return None if path is None else LocalExecutionEnv(cwd=path)


conversations = Conversations(session, env=sandboxed)


def init(tx, cid):
    tx.doc(SANDBOX, conversation_id=cid)["path"] = "/sandboxes/alice"


alice = conversations.create_conversation({"kind": "ownerless"}, agent=agent, init=init)
```

- **A conversation without an environment.** A builder that returns
  `None` gives the call no environment: `require_env` raises and the
  coding tools answer `No execution environment is configured`
  (`tool_error`), as Pi's do; nothing is written. A fork of a conversation
  whose sandbox document is `fork="initial"` starts that way, and gets an
  environment once the app assigns a sandbox in its own commit.
- **Task-owned children.** A call in a child conversation (DE31d, the
  `subagent` tool of DE31e) builds the environment for the child, not
  for its parent. The child copies its parent's agent, `cwd` included, so
  a host that wants a separate sandbox per child selects it by
  `conversation_id` or a document of the child.
- **Host selection.** `conversation.configure(AgentChange(cwd=...))`
  (DE31h) moves a conversation; the next call's environment is built at
  the new `cwd`, and `conversation.env()` / `aenv()` return what a call
  would get (`aenv()` for an async builder).
- A sync builder runs on the scheduler's loop; prefer an async builder
  with `asnapshot` for document reads, as above.
- The selection stores nothing: after a reopen a host passes its builder
  to `Conversations` again and every conversation selects what its
  committed documents and agent say.

Host inputs (`conversation.asubmit`) advertise no tools (DE31), so a host
that wants the model to call the coding tools places its turns with a seed
that authorizes them, as the tests do.

## The local file system (DE32b1)

`LocalExecutionEnv(cwd=...)` implements every file-system method of Pi's
`NodeExecutionEnv`; `watch` (DE32b5) and `list_files` (DE32b6, which Pi's
Node environment does not have) have sections of their own.
Its `id` is `local`: every local environment sees the same files, so
equal ids mean one file namespace whatever the `cwd` (the mutation queue
of DE33d keys files by id and canonical path).

- **Paths** resolve as Pi's Node environment resolves them: `~` and
  `~/…` expand to the home directory, a `file://` URL becomes its path (a
  URL Node refuses stays an ordinary path), an absolute path is
  normalized lexically, a relative one is joined to `cwd`. Symbolic links
  are not resolved; `canonical_path` resolves them (`realpath`).
  `join_path` is Node's `path.join`. The environment takes a path as
  written; trying its other spellings is the coding tools' business (DE33c).
- **Text** reads as Node reads it: `read_text_file` replaces invalid
  UTF-8 and keeps a leading U+FEFF; the text line reader drops only a
  byte-order mark at the start of the file, keeps carriage returns and
  reports whether a newline ended each line. It reads 64 KiB chunks and
  searches and copies each character once, so its time is linear in the
  file even for one very long line; a cancelled `read_line` keeps what it
  read, and the next call continues from there. Writing a `str` encodes it
  as Node encodes a JavaScript string: an adjacent surrogate pair is one
  character, a lone surrogate becomes U+FFFD. `write_file` and
  `append_file` create missing parent directories.
- **Binary readers** (`open_binary_reader`) hold an open descriptor and
  read with `pread`, so `info`, `read` and `scan_lines` keep seeing the
  file that was opened after its path is renamed or replaced (Pi's
  `env-open-reader-v1` vector runs through the production reader). One
  read allocates at most 1 MiB at a time; `scan_lines(start, end=None)`
  streams 64 KiB chunks through DE32a's `LineScanner` and returns its
  `LineScan`. Offsets, lengths and line numbers are exact integers up to
  2^53 − 1; anything else is `invalid`. A directory is `is_directory`, a
  FIFO or device `invalid` (the open does not block). With
  `no_follow=True` a symbolic link as the last path component is
  `invalid`; links earlier in the path still resolve.
- **Directories**: `list_dir` reads a whole directory; `open_dir_reader`
  pages it (`next(max_entries)` returns a `DirPage(entries, done)`),
  skipping entries removed before their metadata is read and entries of
  other kinds. A cancelled page keeps the entries it took, and the next
  `next` returns them first, so a retry still pages every entry exactly
  once. Entries removed while a listing runs are left out. An entry whose metadata cannot be read (other than removed) fails
  the page; the entries taken before it are kept, the failing one is not
  retried. `file_info` and both listings report links as `symlink`
  without following them.
- **Other operations**: `truncate_file` to an exact size (never creating
  a file), `flush_file` (`fsync` through an opened descriptor, which is
  always closed), `flush_dir` (`fsync` of a directory, so the names created,
  renamed or removed in it survive a power loss; anything but a directory
  fails with `not_directory`), `rename_file` replacing the destination, `create_dir`
  (recursive by default), `remove` (`recursive` removes a directory tree
  without following links; `force` ignores a missing path), temporary
  directories and files in the system temporary directory, and `cleanup`
  (kills the commands still running, DE32b3; files stay).

### Limits

- A reader keeps the opened file, not the path. Pi's Node environment has
  the same rule; a tool that needs the current file reopens it.
- `no_follow` checks only the last component (`O_NOFOLLOW`); links in
  earlier components are followed, as in Pi.
- Writes are not atomic: `write_file` truncates and rewrites in place, as
  Node's `writeFile` does. A crash mid-write can leave a partial file; a
  tool that needs atomic replacement writes a temporary file and renames
  it.
- `remove` of a directory without `recursive` is `unknown` ("Path is a
  directory"), as Node's `rm` error maps in Pi.

## The local shell (DE32b3)

`LocalExecutionEnv(cwd=..., shell_path=None, shell_env=None).exec(command,
*, cwd, env, inherit_env, timeout, on_output, spill, window, cancel)` is
Pi's `NodeExecutionEnv.exec` (code in `env/local_shell.py`). It runs on
the caller's thread and returns once the command settled:
`Ok(ShellExecResult(exit_code, spill_path))` or `Err(ExecutionError)`.

```python
from pipy_harness.native.durable.env.types import ShellSpillOptions

result = env.exec(
    "pytest -q",
    timeout=600,
    on_output=lambda text, info: print(info.stream, text, end=""),
    spill=ShellSpillOptions(after_bytes=50_000, after_lines=2000),
    cancel=context.cancel_event,
)
```

- **Command.** A string runs through the shell: `shell_path` if given
  (missing: `shell_unavailable`), else `/bin/bash`, else `bash` on
  `PATH`, else `sh`, always with `-c`. A sequence runs its first item with
  the rest as arguments, without a shell; an empty one, a missing or
  non-executable program and a NUL byte are `spawn_error`.
- **Directory and variables.** `cwd` resolves against the environment's
  `cwd` and must exist before anything is spawned (`spawn_error`,
  "Working directory does not exist"). The command's variables are the
  host's, then `shell_env`, then `env`; with `inherit_env=False` only
  `env`.
- **Output.** `on_output(text, info)` gets every decoded chunk in arrival
  order, `info.stream` naming `stdout` or `stderr`; each stream has its
  own decoder, so a character split across chunks arrives whole. A
  callback that raises ends the call with `callback_error` (the message
  is the exception's text), kills the command, and gets nothing more. The
  local environment delivers everything: it ignores `window`, and
  `info.skipped` is always `None` (the fake remote of DE32b4 omits).
  The durable `bash` tool passes its call's window and counts a skip as
  dropped output (DE33e, [coding tools](durable-coding-tools.md)).
- **Exit.** A non-zero exit is a result, not an error; a command killed
  by a signal exits with 128 + the signal's number. After the command
  exits, a descendant that keeps stdout or stderr open is read until the
  pipes close or stay idle for 0.1 s; the descendant is not killed.
- **Timeout and cancellation.** `timeout` is in seconds, finite, positive
  and at most 2147483.647 (else `timeout`, "Invalid timeout…", before
  anything is spawned). Past it the command is killed and the call is
  `timeout` (message `timeout:<seconds>`), with `exited` (exit code and
  milliseconds) when its own process had exited before (Pi 1.12); a set
  `cancel` kills it and the
  call is `aborted` (set before the call: nothing is spawned).
- **Process groups.** Each command runs in its own process group, and a
  timeout, an abort or a failing callback kills that group only: other
  commands of the same environment keep running. `cleanup()` kills every
  group still running (their calls return exit code 137); it is for the
  environment's owner at shutdown, never for one request.
  On Python without `os.waitid` (macOS before 3.13) the command's group
  is forgotten as soon as its shell exits, so a timeout, abort or
  `cleanup` after that exit no longer kills a descendant that keeps the
  pipes open. A timeout or abort still settles the call: once a command
  is stopped, output after its shell's exit no longer extends the grace
  period (also for a descendant that left the group).
- **Spill.** With `spill`, once the output passes `after_bytes` bytes or
  `after_lines` lines (a partial last line counts), the exact raw bytes
  of both streams, from the first byte, go to a new `pi-output-*.log`
  file in its own temporary directory; `spill_path` names it, also on a
  `timeout` or `aborted` error. The caller owns the file: neither the call
  nor `cleanup` removes it. A spill that cannot be created or written
  fails the call (`unknown`, "Failed to preserve complete shell output:
  …") and kills the command. Spill writes happen on the reading thread:
  a slow disk slows reading, the pipe then holds the command back, and
  the post-exit idle time counts only waiting for output.

### Commands and durable calls

A tool runs a command through `require_env(context).exec(...,
cancel=context.cancel_event)`. When the Session closes or the call is
cancelled, the event aborts the command and its group is killed. When
the host process dies (SIGKILL, power loss) the environment cannot kill
anything: the call is `running` on reopen and settles as any cut call
does (an unsafe call ends interrupted without running again), but the
command's group outlives its host. A command that writes ends at its
next write (its pipe has no reader: SIGPIPE); a silent one keeps running.

The durable coding tools `bash` and `powershell` (DE33e) report such a
group through the store's launch guard (DE16i): on a SQLite store the
call runs `exec` inside `env.launch.guarded_launches(guard, call_id)`,
and the local environment starts its process through `env.launch.launch`,
which records the launch in the store owner's lock file and gives the
shell a copy of the store's guard descriptor. While a command that
outlived its host is alive, every reopen of the store is refused with
`StoreGuardHeld`, naming the call, the shell's process and group ids and
"no recorded completion"; once the group is gone the store opens and the
call settles interrupted. The guard belongs to the calling thread, so it
reaches exactly the commands of that call; an environment that does not
start local processes never uses it. A Session close still kills the
command's group, so a closed store reopens at once.

## The fake remote environment (DE32b4)

A second adapter, for tests and for tools that must not assume a local
file system. `FakeRemote.start(fs_id=None)` (`env/remote.py`) spawns a
child Python process (`env/remote_server.py`) that serves this host's
files and commands through `LocalExecutionEnv`s; `remote.env(cwd=...,
shell_path=None, shell_env=None)` is an `ExecutionEnv` talking to it.

```python
from pipy_harness.native.durable.env.remote import FakeRemote

remote = FakeRemote.start()
try:
    Conversations(session, env=lambda target: remote.env(cwd=target.cwd or "/"))
    ...
finally:
    remote.close()
```

- **Identity.** Every environment of one remote has the remote's id
  (`fake-remote:<uuid>` unless `fs_id` names one); two remotes never share
  one and neither is `local`, although all of them see this host's files.
  A mutation queue keyed by id and canonical path (DE33d) treats each
  remote as its own file namespace.
- **Everything crosses as data.** One JSON object per line in each
  direction (`env/remote_wire.py`): requests, `Ok` values (bytes in
  base64, `FileInfo`, `TextLine`, `DirPage`, `LineScan`,
  `ShellExecResult` as tagged lists) and `FileError`/`ExecutionError`
  with their codes, paths and spill paths. Strings keep lone surrogates.
  The answers are the local environment's, computed in the remote.
- **Calls** are synchronous on the caller's thread; the remote runs each
  call on its own thread. A `cancel` set before the call is sent with it;
  one set while the call waits sends a `cancel` message, and the remote
  answers `aborted`. Readers live in the remote; the client holds their
  handles, and a closed reader answers `invalid` without asking.
- **Commands.** `exec` checks `cancel`, the timeout and the window before
  sending anything, then runs the command in the remote with the local
  shell's rules (process group, timeout, spill to a file in the remote,
  `cleanup` of this environment's commands). Output arrives as messages;
  `on_output` runs on the calling thread. A callback that raises sends a
  cancel, gets nothing more, and the call is `callback_error`.
- **Output windows.** Without `window` every chunk arrives. With one the
  remote samples the output (`env/output_window.py`): the first sample
  goes at once, each later one waits `min_interval_ms` and the previous
  sample's size at `bytes_per_second`, and the last one goes when the
  command ends. Between samples the remote keeps only the shortest tail
  that is more than the window (more than `max_bytes` UTF-8 bytes or more
  than `max_lines` newlines) and omits the rest; the next chunk carries
  `info.skipped` (`bytes`, `newlines`, `ends_with_newline` of the omitted
  decoded text, U+FFFD counting three bytes), holds all output after the
  omission, spans both streams if the output did and names its last
  stream. Output that fits arrives unchanged, stream by stream. An
  invalid window (negative or fractional limits, a negative or infinite
  interval, a rate that is not positive) is `unknown`, "Invalid output
  window: …", before anything runs.
- **Death.** When the remote process dies, every pending call answers
  `unknown` ("The remote environment is gone") at once, and so does every
  later call until `remote.reconnect()` (DE32b5, see
  [Watches](#watches-de32b5)); nothing reconnects by itself. The commands
  of a remote that was killed outlive it, as a killed local host's do.
  `remote.close()` ends the server's input: it kills every command it
  still runs and exits; a host that dies (SIGKILL) ends that input too,
  so its remote commands die with it, unlike local ones.

### Limits

- The fake remote is one connection: a call whose `on_output` is slower
  than its command's output (without a window) queues the output in the
  client; a window bounds it. The remote's answers share one pipe, so a
  client that stops reading holds every call back.
- It serves the host it runs on, under another id: a test can check files
  directly, and a tool must not.

## Watches (DE32b5)

`env.watch(targets, on_change, cancel=None)` reports changes to files and
directories, for hosts that load resources (skills, settings, extension
code) from the environment. It follows Pi's `FileSystem.watch` and
`NodeFileWatcher` in its `polling` mode (`env/local_watch.py`):

```python
from pipy_harness.native.durable.env.types import WatchExclude, WatchTarget

def on_change(change):
    if change.kind == "paths":  # PathsChange: what may have changed
        reload(change.paths)
    elif change.kind == "overflow":  # OverflowChange: rescan everything
        reload_all()
    else:  # FailedChange: stopped with change.error; no calls follow
        report(change.error)

watcher = get_or_throw(env.watch(
    [WatchTarget("skills", recursive=True,
                 exclude=WatchExclude(hidden=True, names=("node_modules",)))],
    on_change,
))
try:
    load_resources(env)  # after watch returned: no change can be missed
finally:
    watcher.stop()
```

- **Coverage on return.** `watch` takes its first snapshot before it
  returns. A host that watches first and loads second cannot miss a change
  made during or after the load: either the load read it, or a later
  snapshot differs. Watching after loading leaves a gap.
- **Targets.** A target may be missing (its creation, and that of its
  ancestors, is a change). Every existing ancestor is compared by
  identity, so a renamed or recreated parent reports the target below it.
  A target that is a symbolic link is followed: changes to the file it
  points to are reported as the target. A directory target covers its
  entries, a `recursive` one everything below it, without following
  links below it; `exclude` skips hidden names and listed names below the
  target, neither watched nor reported.
- **Polling.** Python has no native watcher without a dependency, so the
  local environment always polls (`watcher.mode == "polling"`), every
  `LocalWatchOptions.poll_interval_ms` (Pi's default 2000 ms), set with
  `LocalExecutionEnv(cwd=..., watch=LocalWatchOptions(...))`. Files are
  compared by kind, device and inode, size and modification time, and a
  file of at most 256 KiB modified in the last five seconds also by the
  SHA-256 of its content, so a second write within the timestamp
  granularity is seen. A file that ages out of that window with unchanged
  metadata is hashed once more, so it is not reported again unless its
  content changed. A change undone between two polls can be missed.
- **Reports.** `PathsChange.paths` are absolute paths sorted as JavaScript
  sorts strings; a path covers its subtree. Reports may be spurious, never
  missing while the watcher is healthy. `on_change` runs on the watcher's
  thread; one that raises does not stop watching.
- **Limits and failures.** A tree with more than
  `LocalWatchOptions.max_directories` directories (default 10 000) is
  refused with `invalid` ("Watched paths exceed N directories"), and a
  watched tree that grows past it reports `FailedChange` with that error
  and stops; a watched directory that cannot be read is
  `permission_denied` in the same two ways. A scan that cannot complete
  for another reason (out of descriptors, an I/O error) reports one
  `OverflowChange` and keeps the last complete snapshot; the next complete
  scan reports what differs from it.
- **Stopping.** `watcher.stop()` is idempotent and returns once no
  `on_change` call can start; a call already running finishes first. A
  callback may stop its own watcher. A set `cancel` answers `aborted`
  without starting a watcher.
- **The fake remote** runs the same polling watch in the remote
  (`remote.env(cwd=..., watch=LocalWatchOptions(...))`); changes cross as
  `change` messages and `on_change` runs on a client thread of the
  watcher. `remote.reconnect()` starts a new server in place of a dead
  one (same id, same environments): every watch that was not stopped is
  established again and then reports `OverflowChange`, because nothing
  watched while no server ran; a watch that cannot be established again
  reports `FailedChange`. Readers, calls and commands of the dead server
  stay gone (`unknown`), and reconnecting a live or closed remote raises.
- **Durable state.** Watches store nothing. After a restart the host
  watches again before it loads, and so sees what changed while no host
  ran (`tests/durable/test_env_watch_host.py`, Memory and SQLite, reopen).
  [Reload](durable-reload.md#watching-before-loading-de32b5) says what to
  do with a change.

## Bounded listing (DE32b6)

`env.list_files(path, ...)` lists the files, directories and symbolic
links below a directory at any depth, for indexes such as file
completion (Pi's optional `FileSystem.listFiles`). Both native adapters
implement it; the fake remote walks in the remote. Pi's environments
list through the pi-env daemon, which walks with the `ignore` crate as
`fd --hidden --exclude .git` does; `env/list_files.py` is that walk.

```python
listing = get_or_throw(env.list_files(".", exclude=["node_modules"]))
for entry in listing.entries:  # FileListEntry(path, kind)
    ...
if listing.truncated:
    ...  # a bound ended the listing early
```

- **Order and paths.** Depth first, a directory before its entries,
  siblings in byte order of their names. Paths are relative to the
  listed directory with `/`; a name that is not UTF-8 is decoded with
  replacement characters.
- **Kinds.** Files, directories and symbolic links; links are listed,
  never followed (the listed directory itself may be a link to one).
  Other kinds (FIFOs, sockets) are not listed. A directory that cannot
  be read is listed without its entries; an unreadable listed directory
  gives an empty listing.
- **Skipped names.** `.git` (a directory or a worktree's file) is never
  listed. `exclude` names are skipped with everything below them, at any
  depth. `hidden=False` skips names starting with `.`, unless an ignore
  rule re-includes them (the crate checks hidden names after the ignore
  rules). The listed directory itself is never skipped.
- **What git ignores** (`gitignore=True`, the default), only inside a
  git work tree (a `.git` in the directory or a parent): the
  `.gitignore` files of the listed directory, of its parents and of
  every directory below it, the repository's `info/exclude` (a linked
  worktree's common one) and the global excludes file, rooted at the
  listed directory. A repository root ends the rules from above it,
  also a nested one. The last matching line of the deepest `.gitignore`
  wins, then `info/exclude`, then the global file. Lines compile as the
  native `find` compiles them (`native/tools/ignore_walk.py`, the same
  crate); `.ignore` and `.fdignore` files do not apply. An ignored
  directory is skipped with its entries; listing it directly lists what
  its rules leave. Outside a work tree `.gitignore` files have no effect.
- **Bounds.** `max_entries` (50 000), `max_bytes` (4 MiB; each entry
  counts its UTF-8 path plus two bytes; a larger value is lowered to
  16 MiB less 64 KiB, the daemon's frame) and `timeout_ms` (10 000).
  Before an entry is added, reaching `max_entries`, passing `max_bytes`
  or passing the time ends the listing with `truncated`; a listing that
  ends at exactly `max_entries` is not truncated. `None` is the default.
- **Errors.** A bound that is not a non-negative integer of at most
  2**53 − 1 (a bool, a float, a string) or an `exclude` that is not a
  list of names is `invalid`, checked before `cancel` and before
  anything is listed. A missing path is `not_found`, a path that is not
  a directory (also a link to a file) `not_directory`, a set `cancel`
  `aborted` (checked before every entry). Errors name the listed
  directory.

A durable tool lists through its call's environment
(`require_env(context).list_files(...)`); the listing is a value like
any other result, on Memory and SQLite alike.

### Limits

- The walk is in Python and slower than the daemon's, so `timeout_ms`
  matters for very large trees or slow file systems.
- A global excludes file whose path cannot be read is ignored; the file
  is read once per listing, the `.gitignore` files once per directory.
- Pi's `not_supported` (a daemon released before `listFiles`) has no
  native counterpart: both adapters always list.

## Conformance

`tests/durable/env_conformance.py` ports Pi's `createEnvConformance`
cases, keeping their names. DE32b1 has the binary-reader and
directory-reader cases, DE32b3 the exec cases; DE32b4 runs every one of
them on the fake remote too (`tests/durable/test_env_remote.py`), where
the windowed case meets an environment that omits. DE32b5 adds Pi's nine
watch cases on both adapters (polling every 100 ms, as Pi's polling
conformance run does; a step waits up to six seconds where Pi waits
three). DE32b6 adds Pi's listing cases (`list_cases`, Pi's `listFiles:
true`), which `tests/durable/test_env_list_files.py` runs on both
adapters.

The pinned phase `env-conformance-suite-v1` (DE32b7) compares them with Pi:
`scripts/durable_env_conformance_comparison.py` reruns Pi's
`createEnvConformance` on `NodeExecutionEnv` over a verified reference
(the inventory of all 29 cases, and the 24 cases Pi registers for Node,
with the default watcher and polling every 100 ms), and
`tests/durable/test_env_conformance_comparison.py` runs every native case
on `LocalExecutionEnv` and the fake remote against Pi's outcome, case by
case. Declared: the five listing cases have no Node outcome (Pi's Node
environment does not list), native watches only poll, and a native watch
step waits longer. See [the reference](durable-reference.md#environment-conformance-comparison-de32b7).
