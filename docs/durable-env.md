# Durable execution environments

Pi durable never touches files or processes itself: a host gives each
conversation an `ExecutionEnv`, and tools reach files and commands only
through it. `pipy_harness.native.durable.env` ports that interface from Pi
durable 1.5.0 (`src/env/`), slice by slice
([work order](specs/2026-12-08-durable-de32b-slices.md)). Nothing in the
product uses it yet: no Session, tool or product default changes until a
later slice wires it in (DE32b2 hands it to tool calls).

| Slice | What it adds | Status |
| --- | --- | --- |
| DE32a | The pure line scanner `env/line_scan.py` ([line scan](durable-line-scan.md)) | Landed |
| DE32b1 | The types and the local file system: results and errors, readers on the scanner | Implemented |
| DE32b2 | The environment of a call: the Session's `env` builder, `ToolContext.env` | Open |
| DE32b3 | The local shell: `exec`, cancellation, spill, cleanup | Open |
| DE32b4 | The fake remote environment and output windows | Open |
| DE32b5 | Watches and watching before loading | Open |
| DE32b6 | Bounded listing (`list_files`) | Open |
| DE32b7 | Per-conversation environments and the pinned comparison | Open |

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

## The local file system (DE32b1)

`LocalExecutionEnv(cwd=...)` implements every file-system method of Pi's
`NodeExecutionEnv` except `watch` (DE32b5) and `list_files` (DE32b6).
Its `id` is `local`: every local environment sees the same files, so
equal ids mean one file namespace whatever the `cwd` (the mutation queue
of DE33d keys files by id and canonical path).

- **Paths** resolve as Pi's Node environment resolves them: `~` and
  `~/…` expand to the home directory, a `file://` URL becomes its path (a
  URL Node refuses stays an ordinary path), an absolute path is
  normalized lexically, a relative one is joined to `cwd`. Symbolic links
  are not resolved; `canonical_path` resolves them (`realpath`).
  `join_path` is Node's `path.join`. Stripping `@` and Unicode spaces is
  the coding tools' business (DE33c), not the environment's.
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
  once. An entry whose metadata cannot be read (other than removed) fails
  the page; the entries taken before it are kept, the failing one is not
  retried. `file_info` and both listings report links as `symlink`
  without following them.
- **Other operations**: `truncate_file` to an exact size (never creating
  a file), `flush_file` (`fsync` through an opened descriptor, which is
  always closed), `rename_file` replacing the destination, `create_dir`
  (recursive by default), `remove` (`recursive` removes a directory tree
  without following links; `force` ignores a missing path), temporary
  directories and files in the system temporary directory, and `cleanup`
  (nothing to do until DE32b3 runs commands).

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

## Conformance

`tests/durable/env_conformance.py` ports Pi's `createEnvConformance`
cases, keeping their names. DE32b1 has the binary-reader and
directory-reader cases; later slices add the shell, watch and listing
cases and run the same list on the fake remote environment (DE32b4).
