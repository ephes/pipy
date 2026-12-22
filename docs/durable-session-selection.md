# Ordinary session selection across both kinds (DE44a)

DE44a delivers the shared pieces the ordinary entry points use to choose a
session once both native JSONL trees and durable SQLite stores live in a
workspace bucket. The ordinary SDK factories use them since DE44c
([ordinary SDK](sdk.md#ordinary-sdk-under-the-durable-policy-de44c)), the
ordinary print and JSON modes since DE44d
([headless](durable-headless.md#ordinary-print-and-json-under-the-durable-policy-de44d)),
`--mode rpc` since DE44e
([ordinary RPC](durable-rpc.md#ordinary-mode-rpc-under-the-durable-policy-de44e))
and the interactive `pipy` since DE44f
([plain `pipy`](durable-tui.md#plain-pipy-under-the-durable-policy-de44f)).
Interactive and headless starts with `-r` on a terminal show both kinds
(discovery candidates, a chosen row selected as an exact path with its
displayed identity) under either policy. Since DE44h the released default
is the durable policy ([durable sessions by default](sessions.md#durable-sessions-by-default)).
Explicit `pipy durable …` commands are unchanged.
[DE44 work orders](specs/2026-12-09-durable-de44-slices.md)

## The switch

`PIPY_DURABLE_DEFAULT` (`session_policy.read_durable_default`) is read once
when an ordinary entry point builds its selection. `1` creates new ordinary
sessions durably (a SQLite store on disk, Memory when ephemeral); `0` creates
them with the legacy executor (a JSONL tree, or none with `--no-session`).
Absent, the released default applies: the durable policy since DE44h
(`session_policy.RELEASED_DURABLE_DEFAULT`), so `0` is the operator
rollback; nothing converts an existing session when the value changes. Any other value, including an
empty one, is refused before a file is opened. Existing sessions follow
their own binding under either value.

## Selection

`session_selection.select_session(cwd, request, durable=...)` turns the
ordinary flags into one `Selection` before any host is constructed:
`new`, `open`, `fork` (a child in this workspace) or `ephemeral`, with the
kind and path the one writer binds to. It reads passive discovery only;
it opens no writer and writes nothing. `session_request(...)` maps the
flags and refuses Pi's conflicts as the ordinary CLI does (`--fork` and
`--session-id` each conflict with `--session`, `-c`, `-r` and
`--no-session`; `--fork --session-id` names the child).

| Request | Legacy policy (`0`) | Durable policy (`1` or unset) |
| --- | --- | --- |
| plain start | new JSONL tree | new SQLite store |
| `--no-session` | no tree | Memory |
| `-c`, non-interactive `-r` | open the latest candidate of either kind; none: new | same, but a legacy JSONL latest refuses `legacy_choice_required` |
| `--session <path, ID or prefix>` | open it (either kind) | same; a legacy tree opens because it was chosen deliberately |
| `--session-id <id>` | open the bucket's session with that ID (either kind), else create it as JSONL | …else create it as SQLite |
| `--fork <ref>` | child of the source's kind | SQLite child (a SQLite source always gets one) |

A reference is a path when it contains a path separator or ends in
`.jsonl` or `.sqlite` (Pi's rule plus the store suffix); any other bare
word is an ID or prefix, so a store under another name is given as
`./run.db`. Lookups take an exact ID first, then a unique prefix, in this
workspace and then in all workspaces; a reference matching more than one
candidate refuses `ambiguous`. Without a local match, one global scan
decides: it lists this workspace's bucket (found by its directory) first,
and a match it lists there opens as local, even beside a foreign exact
match. A match only in another workspace asks before forking it here
(declined, or no way to ask: `aborted`); an explicit `--fork` needs no
confirmation. A picker passes the identity it displayed; a
different identity at that path refuses `replaced`. A migrated JSONL
identity follows its DE41 route to the selected store (opened in the
workspace the store binds); a damaged route refuses `recovery_required`,
as does a reference no listed session matches while a route names that
ID. A new ID (`--session-id`, a fork's child ID) that a route names
refuses `exists` when discovery lists a usable session under it (a
migrated session of another workspace), else `recovery_required`. A
durable session opens durably under both policies. Under the durable
policy a legacy latest is never skipped to select an older session.

## Discovery

`session_discovery.discover_sessions(bucket)` lists the candidates of one
bucket without a writer, lease or fence:

- A JSONL tree is one candidate. If its identity has a route to SQLite, it
  is one `sqlite` candidate targeting the selected store, listed in the
  frozen tree's bucket wherever the store lives. After `reverse` it is the
  tree again. A same-ID copy that is not the routed tree is not listed.
- A SQLite store is a candidate only when its committed header names an
  outer `session_id` (a born-durable session). A stage or routed store
  (`legacy_import`) is never listed on its own, and an explicit path-bound
  store opens by exact path only. Discovery reads the header through the
  viewer's read-only connection; SQLite may create its empty `-wal`/`-shm`
  files, which change no committed state and no ranking.

Ranking, newest first: a JSONL tree by its file modification time as
before; a SQLite candidate by its activity marker when the marker's
identity and route generation match its current binding, otherwise a
routed candidate by its route record's modification time, otherwise
oldest. A listing confers no write authority; the writer validates the
binding again under its lease.

## The activity marker

One owner-only marker per store lives in the per-user writer lock directory
beside the route records (`<lock root>/activity/<sha256 of the store's
canonical path>.json`), so it can never collide with a session or user
file. It holds the store identity, the route generation it was written
under (none for a born-durable store), the canonical store path and a
wall-clock time. It is staged, synced, renamed over the old marker and the
directory synced; every write first syncs the lock root and its parent,
as route publication does. Exactly three holders write it: activation after it
publishes the route, the product writer after validation at acquisition
(before its first admission), and the product writer at close (before the
lease is released). A failed acquisition write refuses the open with
`unavailable` before any admission and releases the store. A failed close
write is logged as a content-free warning, and the close still releases the
lease. A failure before the rename leaves the previous marker; a failed
directory sync leaves the new one visible. Discovery, preview, the viewer
and `pipy durable inspect` only read it. A store copied or restored to
another path has no marker there and ranks oldest until its next writer
open.

## New stores and identities

A born-durable store is named `<timestamp>_<id>.sqlite` in the workspace
bucket and its header records `session_id`; product openers that predate
the key refuse it as `incompatible`.
`create_session_store(bucket, id, workspace=..., profile=..., path=...)`
(synchronous, off the event loop) builds and closes the store under a
private name in the bucket, then, under the bucket's exclusive directory
claim and the identity's writer fence (so no activation can publish a
route for it meanwhile), checks the identity and renames it to its final
name (the
selection's `<timestamp>_<id>.sqlite`) without replacing any name, and
syncs the directory. A crash leaves either no store under the final name
or a bound store with zero inputs and no marker, which ranks oldest and
opens by ID, prefix, path or picker. A retried `--session-id` after a lost
acknowledgement opens it. One identity rule serves discovery, store
creation and native tree creation (which checks it under the same claim):
a tree by its header, a store by its committed header, and for stores a
route too. A store moved to
another name binds its old one, is not listed and holds no identity.

An adapter opens a selected store with
`open_durable_product_session(..., expected_binding=selection.binding)`
(both SDKs). The binding is `(session_id, route_generation)`: under the
lease, before any state changes, the header's identity and the route
generation selecting the store must still match, and a born-durable
identity must have no DE41 route, or the open refuses `stale`. An exact path to a path-bound store selects `(None, None)`, which
refuses once the store gains an identity or a route; an exact path to a
routed store selects its identity and generation, and the selection's
workspace is the one the store's header binds (an exact path may name a
store of another workspace). An exact store path refuses `busy` when a
writer kept committing during the header read, `invalid` when it is not a
pipy session store or a born-durable store whose ID a DE41 route names
since (select the session by its ID), and `recovery_required` when its
route cannot be read. Omitting the argument
(`None`) checks nothing. The writer records its activity marker inside a
guarded operation, so cancellation or close cannot overtake it.

Creation refuses a final name that carries a journal, WAL, lock or guard
leftover or that a DE41 route reserves, as product creation does, before
it builds anything. A tree names an identity only when the header the
native loader accepts names it, the same rule discovery lists by: a
damaged or rejected tree names none and never blocks creating another. A store's binding is read from one committed
state: the header reads are retried while a writer commits between them.

Closing any descriptor of a database drops this process's SQLite record
locks on it. Discovery, selection and the identity check therefore read by
name only inside `ownership.passive_reads()`: only while this process
holds no durable database (no owner, no viewer), and while the scope lasts
every other thread's owner acquisition or viewer registration in this
process waits. A fork confirmation is asked after the scope ends, so it
may wait for work that opens a store. While this process holds a
database, selection (other than a plain new session or `--no-session`)
refuses `busy` and discovery raises `DiscoveryBusy`; the running durable terminal accepts an exact sibling store path with
`/resume <path>`. Use the startup picker to browse sessions. The identity check that store and
native tree creation need then runs in a short-lived child process
(isolated, with this process's import path), failing closed.

Discovery refuses what it cannot judge instead of guessing. A store
locked by another connection, or whose writer kept committing through its
header read, is `busy`; a bucket, sessions root, session file or store
(or its `-wal`/`-shm`) that this process may not read, and a store with
extra hard links (no writer opens one), is `unreadable`. Each stops the
whole listing, since the file may be the latest or the asked ID, and makes
every identity taken for creation. Only a verdict on the content (another
schema, no product header, a corrupt database, a tree the native loader
rejects) skips a file, as the native listing skips damaged trees. Files
are recognised by suffix (`*.jsonl`, `*.sqlite`; hidden names never), as
Pi lists `*.jsonl`; an exact path is recognised by content. Only regular
files are read, through non-blocking descriptors, so a FIFO or device is
never waited on; a symlinked store name is not listed and an exact path
through a link to a store refuses `invalid` (the writer opens no store
through a link). A routed destination's header is read too: one that is
missing, no store or does not bind the route's identity and generation
makes the route damaged (`recovery_required` at the frozen tree); one
that is busy or unreadable stops discovery as an in-bucket store does. A
routed identity is listed once, in the frozen tree's own directory (an
exact path applies the route rule by file identity, so a symbolic or hard
link to the frozen tree opens the routed store);
links to one tree are one candidate, and an alias of a bucket directory
is listed once. Discovery reads routes without repairing the routes
directory; an unreadable one makes the candidate refuse
`recovery_required`. An exact path to a damaged file refuses `invalid`, to
an import stage (or a store a reverse deselected) `invalid`, to a copy of
a migrated tree `invalid`, to an unreadable file `unreadable`, and to
nothing `not_found`. A store read through another spelling of its path
(case-insensitive file system) is listed and opened under the spelling its
header binds. Store creation syncs the bucket, the sessions root and its
parent after publishing, since an earlier creator may have died before
syncing them.

Discovery is a snapshot. It does not re-check files, routes or listings
once read: a session created, renamed, replaced, activated or reversed
during a scan may be missed or still shown. That is safe because nothing
is opened on its word alone: the writer validates the selected binding
under its lease (`stale`), DE41's fences refuse a migrated tree's writer,
and creation re-checks the identity under the bucket claim and the
identity's writer fence. The remaining limits are listed in the DE44a
section of the [DE44 work orders](specs/2026-12-09-durable-de44-slices.md).

## Children and picker edits (DE44a2)

Use `--fork <source> --name <child-name>` to start a separate session.
A confirmed copy from another workspace uses the same builder. The
ordinary SDK, RPC and TUI can also fork at a visible entry or clone the
current leaf. Each SQLite child has its own file, session ID and local entry
IDs. The parent's context at the fork entry supplies its first request.
Its own admissions, usage counters and replayable events start empty.
The header records the parent path and inherits its name unless overridden.
A fresh sibling (`/new`, RPC or SDK) starts with empty history and no name.

A child binds the tools of the binding that creates it: the CLI's tools
for a startup child (the built-in tools, `--no-tools`: none), the running
lifetime's for an in-session fork, clone, sibling or switch. A switch to a
store bound with other tools, or with tools but without the ordinary tool
stops, refuses `incompatible` and keeps the source. A switch in the RPC or
the terminal takes the target's own model; when that is not available it
refuses, names the model and keeps the source. The SDK, which gets its
provider from the caller, still refuses a store of another model. Every child is created
with the ordinary tool stops (`pipy.tool-stops`): a fork or clone copies
its parent's document unchanged, a parent without one (it binds no tools)
and a fresh sibling get the ordinary value (DE44i,
[tool stops](durable-tools.md#ordinary-tool-stops-de44i)). A completed
transition of the RPC or terminal route then stores the lifetime's start
(DE44m): its system prompt and `--tool-budget` become the replacement's,
so the effective budget is the running process's, as in an ordinary
transition; a refused one (a `busy` target) stores no start (opening
and closing the target still touch its activity marker).

A fork requires an idle source. Since DE44q a child starts with its
parent's context at the fork entry, as a Pi durable fork does: the
messages the parent's next request would carry, each copied as one row.
Tool calls keep their results; a call whose result comes after the fork
entry gets Pi's synthesized error result (`Tool result unavailable: …`); a
compaction or reset contributes its summary and the entries it keeps; a
migrated store contributes its imported branch, and the compaction summary
that branch appends to the system prompt rides the child's first row; an
extension or MCP agent's prompt-section rows (`pi.system`) are copied as
prompt state, not listed. A child binds the agent its parent binds: the
running lifetime's extension or MCP agent, or the ordinary history agent
when the parent's history carries system messages (a migrated store's
imported ones included, DE44r; the child's header records it as
`history_agent`, so it holds also when a reset left none in the copied
context), so its first request is the parent's request. Before publishing, the child's request for one
more input is proven equal to the parent's; a context that cannot be
copied so refuses `not_supported`. Tasks, receipts, usage, queued input,
display-only entries (recorded bash executions) and a JSONL source's
labels are not copied: labels are display state of that file, and Pi's
durable store has none. RPC `get_fork_messages` and the terminal chooser
list every user message that is its entry's only message; a migrated
store's imported prompts share the seed entry (none before the first
run) and are no fork points, unless the seed holds a single prompt. A
clone copies them. A startup `--fork` of a branch with system messages
(a JSONL tree's, or a store's that copied them) binds an agent (the
child's extension or MCP tools, the built-in `tool_search` or
`codemode`, or else the history agent at its open) and adopts them as a
migrated store's seed does (DE44x): the
proof takes the imported declarations as the authority
(`legacy_seed.adopted`), the child is marked `history_agent` and sends
the ordinary loop's request for the same fork (a store: its parent's).
An imported declaration of a JSONL tree that the child's catalog does not
offer as declared, or an imported removal of a tool it does not offer,
refuses `imported_history` before any store exists, as a stage refuses
`imported_tools`. A child of imported native history (a JSONL tree, a
migrated store's seed) keeps its system messages where they stand, as
its parent does. A legacy JSONL source is read strictly
under its writer fence and copied as its active branch projects for the
ordinary loop (the projection a migration seeds). Model and thinking
settings in the source do not change the destination profile. An
ephemeral lifetime refuses file transitions.
[DE44q](specs/2026-12-09-durable-de44-slices.md)
Switching a running lifetime takes the exact path to a born SQLite session
with the same workspace and compatible profile. The lifetime moves to the replacement before
the source closes: if that close fails, the transition still completes and
reports one diagnostic (the SDK's `diagnostic_sink`, a stderr line on RPC, a
notice after the terminal's redraw).

The startup picker (`-r`) draws on stderr and opens only when stdin, stdout
and stderr are terminals; otherwise `-r` continues the latest session, so a
headless run's stdout keeps only its result. In the startup picker, rename updates the SQLite header. Confirmed delete
removes the database under its writer lease after checkpoint and close.
Both operations check the displayed file, identity, route and name while
holding the bucket and identity claims. Refresh a stale row. Routed stores
and stores held by a writer refuse edits. A reader retaining WAL sidecars
can block deletion. Legacy rows use the ordinary JSONL picker actions.

## Migration source (DE44b)

`session_selection.select_legacy_session(cwd, ref, sessions_root=...)`
resolves the `--session` reference of `pipy durable migrate` with the same
lookup (ID, unique prefix or tree path; local, then one global scan) to a
native session: the tree its route records (else the listed tree) and,
once migrated, the store its route selects and the route generation. It
refuses a match only in another workspace or a tree whose resolved path
is outside this workspace's bucket (`foreign_workspace`), a born-durable
or path-bound store (`not_legacy`),
an exact path to a migrated session's store (`invalid`: give the ID or the
tree) and a damaged route (`recovery_required`). Like `select_session` it
is passive; the DE41 operation checks everything again under its fence.
[Migration command](durable-legacy-migration.md#command)
