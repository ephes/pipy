# Durable release 1.12 bridge

Owner decision of 2026-12-28: pipy durable follows the current Pi release. The
"retain the Pi 1.5 pin" note in the plan is withdrawn. This bridge lists what
Pi durable changed between 1.5.0 and the target, what pipy has, what it still
lacks, and what it leaves out on purpose.

## Target

Literal release `v1.12.0` (2026-12-25), the newest published release on
2026-12-28: commit `145f6b3a1f9239e82e587ad60a17290227ae1b55`, tree
`c7f3243975e004348e8e9e9fb9fa6f6084110c14`. The sources of truth are
[`packages/durable`](https://github.com/earendil-works/pi/tree/145f6b3a1f9239e82e587ad60a17290227ae1b55/packages/durable)
at that commit, its `CHANGELOG.md` sections 1.5.1 to 1.12.0, `docs/spec.md` and
`test/`.

The **pin** is a different thing from the target. The comparison runner still
executes 1.5.0 (`f9a26365`), and its phases compare with 1.5.0 captures. Six
phases and five captures without a phase already run against 1.12.0
([which](../durable-reference.md#the-current-reference-pi-1120)); the others
follow one by one ([below](#moving-the-pin)). Until then a ported 1.12
behaviour that a 1.5 capture contradicts is a declared difference that names
this bridge.

## Rules

- Existing stores and sessions stay readable. A change of a stored shape is an
  optional field, a second accepted shape on read, or a tested migration.
- A package lands whole: code, tests, docs, changelog, review.
- Expected values come from Pi runs or Pi's own tests, never from pipy output.

## Behaviour changes

Order: data loss, recovery and storage first; then changed behaviour; then new
features. **State** is `open`, `landed`, `present` (pipy already behaved so) or
`left out`.

### Data loss, recovery and storage

| ID | Pi 1.12 | pipy at the start of the bridge | State |
| --- | --- | --- | --- |
| B01 | A compaction summary sets no output cap; a summary that hits the limit fails (1.12) | The cap was computed and stored but not sent. A summary cut off at the provider's limit was stored as complete, so the lost part was gone from the context. Claude adapters always ask for 4,096 output tokens | landed |
| B02 | `read`, `edit` and `write` take a path as written; `write` never changes a name (1.11) | A leading `@` was dropped and Unicode spaces became plain ones, so `write` could overwrite another file. The ordinary tools (`read`, `edit`, `write`, `ls`, `grep`, `find`) had the same fault and follow Pi's coding agent now | landed |
| B03 | `FileSystem.flushDir`; a JSONL store with `fsync` puts file names on disk before a marker confirms them (1.8) | Only the files were flushed. A power loss could keep a marker and lose a new sidecar's name | landed |
| B04 | `listDir()` leaves out an entry removed during the listing (1.6) | The whole listing failed | landed |
| B05 | A scheduler pass no longer erases a notification that arrives while it plans (1.5.1) | Cannot happen: a pass re-reads all rows, and a commit publishes while the Session line is held (deviation D1) | present |
| B06 | Task records: `sleeping` with optional `until` and `signals`, wait policy `any`, `wake`; submissions with `notify` (1.6) | Records refused all of these | landed with B30; no new file format |
| B07 | Indexed strings are plain text (SQLite schema 3); empty identities, NUL and lone surrogates are refused (1.8) | The column holds the JSON string literal, which loses nothing. pipy's SQLite file is its own format | left out: a migration of every store for nicer hand-written SQL. Identities stay lossless |
| B08 | JSONL opens read-only (1.5.1) | Every open takes the exclusive lock, so a second reader cannot harm a writer. The product offers no JSONL store | left out until a viewer needs it |

### Changed behaviour

| ID | Pi 1.12 | pipy at the start of the bridge | State |
| --- | --- | --- | --- |
| B10 | More provider errors are retried, and some are not (pi-ai) | A copy of the 1.5 patterns | landed |
| B11 | Only changed prompt sections and tools are sent; another order sends nothing (1.9) | A changed order removes and sends everything again: thousands of tokens and a cache miss | landed |
| B12 | `abort()` returns the queued inputs it withdrew; `onAbort: "keep"` keeps an input queued (1.6, 1.11) | Returns nothing; no `keep` | landed |
| B13 | Compaction settings per conversation (1.5.1) | Only per harness and model | landed |
| B14 | Programs get up to 1 MiB of shell output, start and end; `caller` tells who called (1.12) | The model's last 2,000 lines or 50 KB | landed |
| B15 | A shell timeout says that the shell had already exited (1.12) | Plain timeout message | landed |
| B16 | `read` names the image file; the "no image support" note is a detail, not text (1.6, 1.11) | Old texts; the note stays after a model switch | landed |
| B17 | Tool search follows local `$ref`; a namespace's own words do not match all its tools (1.5.1, 1.9) | MCP tools with `$defs` are not found by their parameters; every tool matches | landed for durable sessions. The ordinary loop follows Pi's coding agent |
| B18 | Code mode warns when a schema-less tool's text was cut (1.8) | Silent | landed |
| B19 | A direct call of a script-only tool says how to reach it (1.11) | "Tool X is not available" | landed |
| B20 | A script whose deadline passed while it did not run lists the calls it made (1.11) | Empty list | landed |
| B21 | A tool result's duration runs from the call's first run (1.6) | The last attempt's time | landed |
| B22 | Transcript gaps: one gap per run, no lost `earlier` marker (1.11) | Three wrong cases; display only, no product module uses the class | landed |
| B23 | Retry status carries `from`; untagged section keys are free text; image tokens are summed (1.9, 1.9.1) | Old shapes | landed for `from` (compaction retries; pipy stores no generation retry status) and the keys. Image tokens left out: no pipy provider reports them |
| B24 | Tagged unions for parks, wraps, hook results, commit results (1.6.1) | Python has its own types or untagged dictionaries | left out: pipy's types and the one key of each hook result already tell them apart |

### New features

| ID | Pi 1.12 | State and reason |
| --- | --- | --- |
| B30 | Signals, sleeps on signals, wait policy `any`, `notify` (1.6) | landed; [how it works](../durable-task-runtime.md#signals-and-waits-for-any-task-pi-16). The built-in generation and compaction tasks record no `wake` |
| B31 | Tools that park; nested calls without waiting (1.6) | landed; [how it works](../durable-tools.md#tools-that-sleep-pi-16). A park waits only for the tool's own nested calls: pipy's tools own no other tasks, so `createTask` is left out |
| B32 | Gates: a `beforeTool` hook holds a call for an answer (1.6) | landed; [how it works](../durable-hooks.md#holding-a-call-for-an-answer-pi-16) |
| B33 | Tasks started by `afterTools` and `onYield` hooks (1.6) | landed; [what differs](../durable-hooks.md#tasks-that-decide-aftertools-and-onyield) |
| B34 | `onRunEnd` hook (1.11) | landed; [what differs](../durable-hooks.md#seeing-every-run-end-onrunend) |
| B35 | Code mode: `api()`, short section and description, any spelling of a tool name, namespaces from extensions (1.6, 1.9) | landed; [how it works](../durable-tools.md#code-mode-api-pi-19). Left out: namespace objects that an extension declares; pipy groups tools by name prefix, and an extension only names the pending ones (B37). The changed guest ends scripts that are in flight during the upgrade, once |
| B36 | A tool's `subject` in nested results and code mode rows (1.11) | landed; [what differs](../durable-tools.md#ended-nested-calls-aborts-and-the-per-call-signal-de25d) |
| B37 | Code mode parks (1.11) and pending namespaces (1.10) | parking landed; [how it works](../durable-tools.md#a-script-that-sleeps-pi-111). Pending namespaces landed for extensions; [how it works](../durable-tools.md#tools-that-arrive-later-pi-110). pipy's own MCP tools never arrive mid-session, so they do not use them |
| B38 | Images fitted before they are stored (1.6) | landed for tool results, with or without an agent; [what differs](../durable-tools.md#images-fitted-before-they-are-stored) |

### Left out

- The `pi-images` WebAssembly processor, its workers and the Photon fixes: pipy
  uses Pillow.
- IndexedDB, the Chord store and its migrations: pipy has no such backend.
- Windows shell fixes: the durable shell runs on POSIX.
- SQLite's group commit in few statements and `LIMIT +?`: performance for a
  remote SQLite, which pipy does not offer. Deviation D1 stays.
- `openFileSearch`: a completion helper; pipy's interface has its own.
- `pi.` as an input kind for hosts: pipy gives those names a meaning.

### Refactors without a behaviour change

Import paths from Chord; tagged internal unions; `run-ends.ts`, `parks.ts` and
`namespaces.ts` split out; `search.ts` moved to pi-codemode; SQLite split into
rows, statements and commit; image encoding split from Photon.

## Moving the pin

`just durable-repin` only recomputes the digests of the fixture manifests. It
does not move the upstream pin. The phases move one by one to the second
verified reference, `scripts/durable_pi_current.py`. For each phase:

1. Run its driver over the current reference and adapt it to renamed Pi APIs.
2. Let the phase script read that reference and pin its sources there, and take
   the capture from that run. Record the
   [disposition](../durable-reference.md#the-current-reference-pi-1120).
3. No native difference without a row above. A phase that fails because pipy
   lacks a row's behaviour stays on 1.5.0.

The runner's own six cases move last, together with `PIN` and `TREE` in
`scripts/durable_pi_comparison.py`. A first run of them against 1.12.0 on
2026-12-28 matched the 1.5.0 traces for `kernel-memory-v1`, `context-heads-v1`,
`durable-abort-v1` and `env-conformance-v1`. `harness-round-v1` and
`tool-recovery-v1` differ, among others, in the versions of `pi.generation`
(3) and `pi.tool` (5).

## Staying current

`just durable-upstream` prints the pin, the bridge target and the newest
published release. With a local Pi checkout it adds the size of the difference
in `packages/durable`. It is a manual check without CI or a schedule. Run it at
the start of a durable package and when a Pi release is announced. When a newer
release exists, write the next bridge from the target of this one; do not wait
for a milestone, and set `TARGET` in `scripts/durable_upstream.py`. The command
reads the pin from the comparison runner.
