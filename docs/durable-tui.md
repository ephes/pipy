# Opt-in durable terminal UI (DE42, in progress)

`pipy durable tui` drives one durable SQLite store from the ordinary
terminal UI. It is opt-in: plain `pipy` still runs the synchronous loop on a
JSONL session tree unless the durable session policy selects a durable
session ([plain `pipy` under the durable policy](#plain-pipy-under-the-durable-policy-de44f));
the default switch is DE44h.

```bash
pipy durable tui --store ./run.sqlite --workspace . \
  --provider openai-codex --model gpt-6.1-sol
```

A missing store path creates a new store; an existing one is opened exactly,
as `pipy durable resume` opens it. `--provider` and `--model` are required,
`--thinking`, `--no-tools` and `--restart-limit` work as for `start`, and
the workspace's extension and MCP tools are bound as for `start`
([host wiring](durable-tools.md#host-wiring-de24e2c)). The
command needs a real terminal on stdin and stderr and refuses otherwise
(`terminal_required`) before it touches the store.

## What you see

The transcript is drawn only from committed facts. The store's completed
view and each later committed snapshot go through the committed event
projection, the ordinary reducer and the ordinary TUI renderer, so rows look
as in the normal TUI and each committed row appears once, also after a
reopen. Extension and MCP tools' calls are drawn with the renderers the
ordinary session draws stored calls with (the tools' own renderers, the
resolvers extensions registered, the MCP tools' titles; DE44za), in the
editor and in line mode. A prompt appears when its admission has committed, not when it is
typed. Tool calls are drawn as stored (no edit preview from today's files),
and a failed run shows its cause once.

On reopen the TUI resumes what the store left unfinished, once: an
interrupted unsafe tool call settles as one uncertain error result under its
original call, and the run continues to its answer. A store whose runs have
all ended opens without dispatching anything. A held run is reported; its
operator decisions stay `pipy durable adjudicate-interrupted`,
`pipy durable verify-blocked` and `pipy durable authorize-retry`. A prompt
beside a held run is refused (`busy`) rather than queued, so nothing is
committed that the transcript does not show.

An operator retry (DE19c) runs only under its explicit selection, which the
TUI does not take. When a reopen finds an authorized retry waiting, the TUI
names its task in the `pipy durable resume --task ... --resolution-nonce ...`
command to run and takes no input until then (a prompt would be refused
behind the waiting retry). After that headless resume, a reopen paints the
retry's answer once, as an attempt of the retried prompt's run, below the
later prompts.

A bash execution that `pipy durable rpc` recorded (DE43f) is drawn as a
restored `!` command, its `$ command` row and output rows, at its committed
place, also when it was recorded before the first prompt; other display-only
host entries draw nothing. A tool result is the same committed result the
RPC and SDK modes return: a long `bash` output shows the ordinary collapsed
box with its tail and the `Full output:` spill file.

A running tool call is drawn as in the ordinary TUI (DE42t): its row is
pending from the commit that starts the call and shows the call's current
committed output (a `bash` call's output window, the latest progress of
any other tool; each stored progress replaces the previous output), the
nested calls of a running `codemode` call with their status, and, for a
subagent call, the child conversation it names (`Subagent conversation
<id>`). The row turns into the ordinary result row when the result
commits. Output appears as it is stored (tool progress is a throttled
deferred commit), not chunk by chunk. A parallel round has one live row at
a time: the next call's row waits, with its latest output, until the
earlier call's result is drawn, so results stay under their calls in call
order. A reopen paints a call that was running when the TUI died once,
with its stored output; a replay-safe call that then runs again replaces
that output in the same row, and an interrupted unsafe call settles there.
The read-only viewer draws running rows the same way.

A kill while an answer streams loses only what was not stored yet: the
reopen turns the stored partial into one aborted answer row, asks the
provider again and paints the new answer once.

## Busy input and streaming (DE44s)

While a run executes the editor stays open, as in the ordinary TUI and Pi:

- **Enter** queues a steer and **Alt+Enter** a follow-up. Each line is
  admitted through the product's busy admission (the ordinary RPC's
  `prompt` with a streaming behaviour), so it is committed in the store
  before it is shown and survives a kill. Queued lines are shown below the
  transcript as the ordinary TUI shows its queue (`Steering: …`,
  `Follow-up: …`); the rows are the store's queued inputs, so a reopen
  shows inputs another lifetime queued, and a row leaves when the run's
  boundary places its input (Pi places steers after a tool round or at
  the end, follow-ups at the end). A line that arrives after the run's end
  was committed, or while Escape's abort is withdrawing the queue, is not
  queued: it waits in memory (not across a kill) and runs as the next
  prompt.
- **Alt+Up** withdraws every input still queued (Pi durable's
  `Submission.abort`; one already placed stays in the transcript) and puts
  them into the editor ahead of the draft, steering first. It works at the
  idle prompt too, where a failed run leaves its queue waiting.
- **Escape** does the same before it aborts the run.
- A `/` or `!` line typed meanwhile (Enter or Alt+Enter) runs when the run
  ends (a notice says so); it is never sent to the model.
- Text typed and not submitted stays in the editor after the run.

The answer streams: the thinking and text the provider has streamed so far
(the generation's held partial, DE26) are drawn in the live region while
the run executes and are replaced by the committed answer row, never
stored or painted as history. Each committed row clears the streamed text
first, so a streamed answer and its committed row are never on screen
together. After a kill the reopen draws the stored partial until the
recovery commits it as the aborted answer it becomes, then the new
attempt's stream; a retried attempt's stream replaces the failed one's.
The stream is drawn as the Session holds it (at most every 100 ms), not
chunk by chunk. Busy input during `/compact` is not taken (Escape still
cancels), and streamed tool-call arguments are not drawn. Limits are listed
in the [DE44s work order](specs/2026-12-09-durable-de44-slices.md).

## Fork and clone (DE42u1)

`/clone` forks the bound conversation at its newest visible entry; `/fork <entry-id>` forks at that durable entry (the
product's `clone()` and `fork(entry_id)`, DE30f). The store's binding moves
to the fork in the same commit, so later prompts, compactions and every
reopen use the fork, whose model context is the parent's at the fork
entry. The TUI then clears the conversation rows and draws the fork's
view, as Pi redraws its chat after a fork, and names the fork in a notice.

A fork's view starts with its ancestors' history through the fork entry.
Those rows are drawn once as restored history (as Pi draws a forked
session, and as the ordinary TUI draws a resumed branch): prompts, answers,
tool calls with their results, a stopped turn's error, recorded `!`
commands at their place (from their display entries; an inherited prompt is
always drawn as a prompt, whatever its text). Their runs belong to the parent, so an inherited
answer shows no run-level failure line and an inherited tool result no
`Took` time. The fork's own rows follow as for any store. A forked store
reopens and paints the same way, and the read-only viewer paints it too.

A refused fork shows one line and keeps the binding: `Nothing to fork yet.`
(an empty conversation), `No visible entry N to fork at.`, `Send a prompt
first: ...` (a migrated store before its first prompt seeds it), and the
product's code otherwise. While messages a failed run kept are still queued,
these commands, `/new` and `/resume` say so: Alt+Up takes them back into the
editor, and the next prompt runs them first. A migrated store whose history cannot be seeded turns read-only
with its reason, as a prompt does. `/fork` takes at most one argument, an
entry ID of 1–16 ASCII digits that is not zero; any other argument (and
any argument to `/clone`) shows the usage line.

### Choose a prompt or inspect the tree (DE42u2)

Use bare `/fork` to edit an earlier prompt. The picker lists committed
prompts on the current branch, including inherited prompts, newest first.
Each preview starts with its entry ID. Use the arrow keys to choose a
prompt and Enter to fork immediately before it. The editor opens with its
full text. Edit and submit when ready. Escape cancels the picker. If the
prompt has no preceding entry, the TUI explains why it cannot fork there.

`/tree` lists the path from the root to the current conversation and then
its direct fork children. Each fork shows its parent and inclusive fork
entry. The active range runs from the context start to the latest visible
entry. `first` means the first visible entry, `empty` means there are none,
and `marker` identifies the entry that set the context start. Listing the
tree keeps the current binding.

## Abort with Escape

Escape while a run executes aborts it, as Escape aborts a streaming run in
Pi: the TUI calls the product's `abort()` (DE43c4,
[product session](durable-product-session.md)), which marks the run's live
work in one commit; the run's own execution then ends it `aborted`. A
provider request in flight is cancelled, a running tool call gets its
cancel signal and the abort waits for its physical exit (its result stays
under its call), and the transcript draws the run's committed end as the
ordinary TUI does (`Operation aborted`, once; a reopen and the read-only
viewer draw it the same way for any aborted run). The editor is ready
again and the next prompt starts a new run. The same holds for the run a
reopen resumes.

Escape during `/compact` cancels the compaction (the product's `abort()`
marks the live compaction too) and shows Pi's `Compaction cancelled` error;
nothing is summarized. A second Escape while the abort waits starts no
second abort; Escape stays armed until the work ends, so an Escape that
came before the prompt's run started (and so aborted nothing) can be
repeated once it runs. Keys typed before the editor is back are not
taken, as at the end of any run. A refused abort (for example `incompatible` when the tool
catalog changed since the run started) shows `Error: durable session
refused (<code>)`, as other refused controls do, and the run continues;
Escape tries again. An idle Escape does nothing: Pi's double Escape on an
empty editor (`doubleEscapeAction`: tree or fork selector) is not in the
ordinary pipy TUI either.

EOF (Ctrl+D on an empty editor), `/quit` or `/exit` disconnects: the
transcript watch stops, the product session closes and releases the store,
and the terminal mode is restored. Ctrl+C disconnects too (exit code 130),
also while a run executes: unlike Escape it aborts nothing, and the run
stays resumable.

If painting a committed row fails, the transcript watch ends: the TUI shows
the error, takes no further prompt (nothing is drawn twice or guessed), and
reopening the store paints its committed state again. The prompt whose run
was painting may already be committed and may have acted, so check the
reopened state before retrying. A store whose committed history the
projection refuses (for example a run started by a continue before any
input) shows a notice and takes no input; the headless commands still work.

## Read-only viewer (DE43d2)

`pipy durable tui --read-only --store PATH --workspace DIR` paints a store
another process drives, through the [read-only viewer](durable-viewer.md):
no store lease and no profile; it never writes, recovers, resumes or runs
anything. The transcript is drawn exactly as above, from the committed
baseline and then from each committed state a private thread polls (every
50 ms). A run's rows appear as its writer commits them; a store a killed
writer left unfinished is shown as committed, without a working row, until
the next writer recovers it, and that recovery is drawn once. The viewer
follows the conversation the store was bound to when it opened: after a
writer's `/fork` or `/clone` it keeps showing the parent (which no longer
changes) and the fork's rows appear only in a reopened viewer.

Every typed line other than `/quit` and `/exit` shows a notice and is not
sent; Ctrl+O expands tool output, and other hotkeys show the notice. EOF,
`/quit`, `/exit` and Ctrl+C (exit code 130) close the viewer and restore the
terminal. If the view stops (for example a store that can no longer be
read), an error line says so; disconnect and reopen to continue.

## Plain `pipy` under the durable policy (DE44f)

An interactive `pipy` start reads `PIPY_DURABLE_DEFAULT` once and resolves
its session flags (`-c`, `-r`, `--session`, `--session-id`, `--fork`,
`--no-session`, `--session-dir`) through the
[ordinary selector](durable-session-selection.md) before it builds a host.
A durable selection runs this terminal session; otherwise the ordinary TUI
runs unchanged:

| Selection | Terminal |
| --- | --- |
| A new session under `1` or with the variable unset (the default since DE44h; plain start, `-c`/`-r` with no session yet, a new `--session-id`) | A born-durable SQLite store `<timestamp>_<id>.sqlite` in the workspace's session bucket |
| `--no-session` under `1` or unset | Memory: no session file |
| An existing durable store or a migrated session (`-c`, `-r`, ID, prefix or path), under either value | That store, opened with its selected binding |
| A JSONL tree, a new session under `0`, `--no-session` under `0` | The ordinary TUI |

```bash
pipy --native-provider openai-codex --native-model gpt-6.1-sol
# later, under every value: continue the same store
pipy -c --native-provider openai-codex --native-model gpt-6.1-sol
# rollback: new sessions in the ordinary (legacy) TUI
PIPY_DURABLE_DEFAULT=0 pipy --native-provider openai-codex --native-model gpt-6.1-sol
```

Everything above applies (committed rows, the resumed unfinished run,
Escape, `/compact`, `/tree`, Ctrl+O). The session uses the ordinary
SDK's durable binding ([DE44c](sdk.md)): the model, provider and thinking
level come from `--native-provider`/`--native-model`/`--thinking`, the
settings' defaults or, as in the ordinary terminal, the saved `/model`
default or an available provider; a reopened store runs on the model
stored with it ([DE44zk](#models-sign-in-and-settings-de44zk)). The
retry policy comes from the settings, and a new store's
system prompt is the ordinary one with the same tools (listing the skills
the read tool can load, unless `--no-skills`). The seven built-in
tools are bound (DE44i) with the ordinary loop's
[tool stops](durable-tools.md#ordinary-tool-stops-de44i) stored in the
session; `--no-tools` binds none. Since DE44l the activated extensions'
and the configured MCP servers' tools are bound too, with the ordinary
tool flags and `defaultTools` setting
([the ordinary tool catalog](durable-tools.md#the-ordinary-tool-catalog-de44l));
their notices appear in the transcript. A store continued with another
catalog takes it from its next run on (DE44p). A positional prompt is sent as the first
input, as in the ordinary TUI.

`-r` on a terminal under either policy opens the ordinary session picker over both
session kinds (this workspace's sessions and, in the all scope, every
workspace's), ranked as the selector ranks them; a migrated session is one
row. Picking a durable store opens it here; picking a legacy JSONL session
opens it in the ordinary TUI (a deliberate choice). The picker can rename and delete an available born store or legacy tree.
Cancelling ends the start with exit code 0.

A migrated session (DE41) shows its imported branch once, as restored
history above its durable rows, before and after its first prompt seeded
it; a `/clone` of it in `pipy durable tui` shows the same prefix. The rows
are read from the seed (`DurableProductSession.imported_history()`), so a
read never seeds or writes. The read-only viewer paints the same branch once
above the committed rows (DE44j, `DurableViewer.imported_history()`).

What the binding cannot keep refuses by name before any session write
(`pipy: <capability> is not supported by a durable ordinary session yet;
<next action>`, exit code 2): a store `pipy durable` created with tools
(`tools`), an extension tool that presents other tools beside durable
code mode and `tool_search` with tools to load together, or that changes
`codemode`'s declaration (`reaching_tools`, `prepare_loadout`; presented
as in the ordinary session otherwise since DE44zb and DE44zj, and MCP resource tools, an extension
tool with `reaches_tools` and a deferred tool the selection names are
bound since DE44y), an extension that registers `before_agent_start` hooks beside listed MCP servers or with a model that takes mid-conversation system messages, or `mcp_servers_change` hooks beside the built-in MCP (`extension_hooks`; every other event runs, [DE44v](durable-hooks.md#ordinary-extension-hooks-and-commands-de44v), [DE44z](durable-hooks.md#the-other-events-de44z), [DE44zc](durable-hooks.md#before_agent_start-and-mcp_servers_change-de44zc), [DE44ze](durable-hooks.md#provider-request-and-header-hooks-de44ze)), a model of a provider an extension registers that the extension does not list (`extension_providers`, DE44za; a model it lists runs on its provider since DE44zd, [extension providers](durable-hooks.md#extension-providers-de44zd)), and a positional prompt that is a
`/name` no extension command, skill or prompt template claims (after
leading spaces, as a typed line; a positional `!` line runs since
[DE44zl](#shell-lines-de44zl)). A typed or positional extension command
runs after the terminal's own commands and sends nothing; a typed prompt,
steer or follow-up meets the `input` hooks first (DE44v) and its file
references resolve from the text they leave (DE44t). A picker scan that
cannot list completely refuses as `-c` does (`busy`, `unreadable`). When
the picker's two scans (this workspace's and all workspaces') list one
path bound two ways (a session of this workspace migrated or reversed
between them), the start stops with `stale` before the picker appears.
A chosen row is opened only as it was listed: a different kind or route
generation refuses `stale`, a session that is gone `not_found` and one
replaced by another identity `replaced`. Running `-r` again lists afresh. A
store `pipy durable` created with model tools (no ordinary stops) refuses
`tools` when it opens (`pipy: durable session unavailable: tools`, exit
code 1); another tool selection on an ordinary store is taken at the next
run boundary (DE44p). A typed
`/name` that no built-in, skill or prompt template claims
shows a notice and is not sent ([`!` lines run](#shell-lines-de44zl)). A prompt's `@path` and `@image:`
references resolve as in the ordinary terminal
([DE44t](durable-generation.md#input-references-de44t)). Settings and
resources (DE44m) resolve as in the ordinary terminal: the start's system
prompt (prompt flags, context files, skills, `--skill`), `--tool-budget`
and `--api-key` (never stored) as in the
[print route](durable-headless.md), stored when the store opens, also
when continuing one (a migrated store: with its first, seeding
admission); the settings theme and `--theme` apply as in the
ordinary terminal; a typed or initial `/name` a skill or prompt template
claims is sent as its expansion, and one a skill cannot run (an unknown
`/skill:name`) passes through as an ordinary turn, so its file references
resolve. `/new`, `/resume`, `/fork` and `/clone` store the start in
their replacement. Use `/fork [entry-id]` or `/clone` for a
[file-backed child](durable-session-selection.md#children-and-picker-edits-de44a2),
`/new` for an empty sibling, `/name <name>` to rename, and
`/resume <store-path>` to switch an idle session. Limits are listed in the
[DE44f work order](specs/2026-12-09-durable-de44-slices.md).

### Project trust (DE44u)

Plain `pipy` under the durable policy resolves project trust as the
ordinary TUI does, before the durable terminal paints and before any
session write. In a workspace with protected project resources (a
`.pipy/` settings file, extensions, skills, templates, commands,
`SYSTEM.md`, `APPEND_SYSTEM.md` or `mcp.json`, or an `.agents/skills`
folder) and without `--approve`/`--no-approve`:

1. The global and `-e` extensions' `project_trust` hooks run in order with
   the terminal's UI (`ctx.has_ui` is true; their `select`, `input` and
   `confirm` dialogs are drawn on the terminal) until the first one
   answers `yes` or `no` (later hooks do not run), which decides, saved
   with `remember`.
2. Otherwise the saved decision or `defaultProjectTrust` applies, and
   when neither decides the ordinary `Trust project folder?` question is
   asked. The answer is saved in the same trust store (`trust.json`);
   the `this session only` choices are not.

An untrusted project shows the ordinary warning after the session's rows
(`This project is not trusted. ...`). `/trust` opens the ordinary trust
selector and saves a decision for the next start; the running session
keeps its trust. The extensions the `project_trust` decision activated
are the ones the session binds: they are activated once, as in the
ordinary start (print, JSON and RPC too; those ask nothing and run the
hooks without a UI, as their ordinary forms do). The question and the
hooks' dialogs are drawn on stdout, as in the ordinary start: with stdout
redirected (`pipy > file`; this terminal paints on stderr) nothing is
asked, the hooks run without a UI and an undecided project stays
untrusted for that lifetime.

### Line mode (DE44w)

The input runtime follows the ordinary rule: `--input-runtime auto` (the
default) on a terminal (stdin and stderr) is the terminal editor above;
`--input-runtime plain`, `readline`, `slash-menu` or `prompt-toolkit`, or
no terminal (for example prompts piped into `pipy`), is a line-mode REPL
over the same durable session, as the ordinary route then runs its
line-mode REPL. An explicit runtime that cannot start here (an editor
runtime without a terminal, `prompt-toolkit` not installed) refuses with
the ordinary startup message before any session write.

```bash
pipy --input-runtime plain \
  --native-provider openai-codex --native-model gpt-6.1-sol
printf 'first\nsecond\n' | pipy -c
```

Each line is read by the ordinary input adapter the flag names, after the
ordinary input separator. What commits is printed by the ordinary
line-mode renderer: the prompt, tool calls with their results and errors
on stderr, answers on stdout. The session is the one the editor drives:
the same store, binding, settings, file references, extension commands
and `input` hooks (DE44v), `/mcp` and its changing forms (DE44za, DE44zh; the editor opens the ordinary manager view, the line mode runs the forms without a UI; a changed server's tools are taken at the next idle admission; a changing form refuses by name while a run is live or queued), skill and template commands, `/compact`, `/tree`, `/fork <entry-id>`, `/clone`, `/new`,
`/name`, `/resume <store-path>`, refusals and notices; a reopened store
resumes its unfinished run once and prints it. Ctrl+C while a run or
`/compact` executes aborts it through the product (`Operation aborted`,
`Compaction cancelled`);
a second Ctrl+C while that abort is pending disconnects (exit code 130;
the next start resumes what was committed). Code of a tool or a hook that
blocks cannot hold it longer than 2 seconds
([blocked code](durable-hooks.md#code-that-blocks-or-exits)). Ctrl+C at the prompt, EOF,
`/quit` and `/exit` end the session with exit code 0.

As the ordinary line mode, it reads no input while a run executes,
prints no restored history on a reopen (only what commits from then on),
forks at the newest entry on a bare `/fork` and answers `/trust` with the
ordinary line-mode notice. Unlike it, answers appear when they commit
(not streamed, no `Working...` line), a tool call with its result, there
is no startup header and no footer row (working directory, context
usage, model), the built-ins the line REPL has besides `/model`,
`/login`, `/logout` and `/settings`
([DE44zk](#models-sign-in-and-settings-de44zk)), `/export`, `/share`,
`/import` and `/reload` ([DE44zn](#export-share-import-and-reload-de44zn))
and `/copy`, `/session`, `/hotkeys`, `/changelog`, `/thinking` and
`/scoped-models`
([DE44zm](#copy-session-hotkeys-changelog-thinking-and-scoped-models-de44zm))
(which run as in the ordinary line REPL) show the durable session's
notice, `!` and `!!` lines run and are
recorded ([DE44zl](#shell-lines-de44zl)), and `/compact` on a
store without input is refused (`no_input`). The comparison is recorded in
the [DE44w work order](specs/2026-12-09-durable-de44-slices.md).

### Models, sign-in and settings (DE44zk)

On plain `pipy` the editor's `/model`, `/login`, `/logout` and
`/settings` and its model and thinking hotkeys act as in the ordinary
editor; the line mode runs the commands as the ordinary line REPL does.

```bash
PIPY_DURABLE_DEFAULT=1 pipy   # no provider configured yet: no store is created
# /login openai-codex, then /model gpt-6.1-sol; the first prompt creates the store
pipy -c                       # continues on the model stored with the session
```

- A new session without a model (no `--native-provider`/`--native-model`,
  no settings default, no saved `/model` default and no provider the
  environment or a login makes available) starts without a store and says
  so. `/login` signs in, `/model` chooses a model, and the first prompt
  then creates the store and runs. Before that a prompt is not sent, and
  `/compact`, `/tree`, `/fork`, `/clone`, `/new`, `/name` and `/resume`
  answer that nothing is stored yet. (The ordinary terminal answers with
  its offline fake model instead; a durable session has none.) An
  `--api-key` without a model is refused at the start: the key belongs to
  the starting model.
- `/model <ref>` switches (in the editor for the session, an inexact one
  opens the selector, whose save key also saves the default; in line mode
  it saves the default too), Ctrl+L opens the selector, Ctrl+P and
  Shift+Ctrl+P move to the next or previous model in the `enabledModels`
  scope, Shift+Tab cycles the thinking level, Ctrl+T folds thinking and
  Ctrl+O tool output. Each model or thinking change is stored with the
  session, as RPC `set_model` stores it, and takes effect from the next
  run on; a reopen and a run resumed after a crash use it. A command typed
  while a run executes runs after it. A provider with no login or
  environment key here is unavailable (`--api-key` serves only the
  starting provider), and a store opened read-only, or a migrated one
  whose history cannot be seeded, takes no change.
- `/login` and `/logout` run the ordinary sign-in on the terminal. A
  logout keeps the session's model (its next run fails at the provider
  until you sign in again or choose another model).
- `/settings` opens the ordinary settings dialog (the settings view in
  line mode); its model, sign-in and thinking actions act as above.

`/export`, `/share` and `/reload` run since
[DE44zn](#export-share-import-and-reload-de44zn), and `!` lines since
[DE44zl](#shell-lines-de44zl). The reasons and the remaining differences are in the
[DE44zk work order](specs/2026-12-09-durable-de44-slices.md).

### Export, share, import and reload (DE44zn)

On plain `pipy` (the editor and the line mode) `/export`, `/share` and
`/reload` act as in the ordinary editor; `/import` names why it does not.

```bash
PIPY_DURABLE_DEFAULT=1 pipy
# /export              -> pipy-session-<session file>.html in the workspace
# /export notes.jsonl  -> the session as a native session JSONL
# /share               -> the same page as a secret GitHub gist
# /reload              -> settings, keybindings, resources and models read again
```

- `/export [path]` writes what the ordinary export writes: the HTML page
  (the default name is the session file's, `pipy-session-<stem>.html`)
  or, for a `.jsonl` path, the session as one native branch, with the
  ordinary messages (`pipy: exported native session HTML to ...`,
  `Nothing to export yet.`, `Cannot export in-memory session to HTML.` on
  `--no-session`). The records are the session's messages as
  `get_messages` lists them, each named after its durable entry
  (`durable-<entry ID>`); a migrated store's page holds its imported tree
  as imported and then the new writes, as the
  [reverse migration](durable-legacy-migration.md) would write them. What
  a durable store does not record is not in the file: record times (each
  record carries the export's time), compaction summaries, model and
  thinking-level changes and labels; a `bash` record of RPC `bash` has no
  native form and is left out. The store's directory (it holds the session
  file and its SQLite sidecars) is refused as a destination. A migrated
  store's JSONL export is refused with the migration's line (no native
  file with the migrated session's ID is written while the store holds
  it); its HTML export works.
- `/share` uploads that HTML page as a secret gist (`GITHUB_TOKEN` or
  `gh auth login`; Escape cancels in the editor) and prints the URLs.
- `/import` shows why it is not available: an imported JSONL is a native
  session, which a durable session can only take through a migration;
  start with `PIPY_DURABLE_DEFAULT=0` to import it.
- `/reload` re-reads the settings (and their theme), the editor's
  `keybindings.json`, the skills, prompt templates and context files, and
  the model list and sign-ins, then stores the system prompt and tool
  budget composed from them with the session: the next run sends them, a
  reopen and a run resumed after a crash too. Typed while a run executes,
  it runs after the run. Extensions and MCP servers stay the ones the
  session started with (the reload says so; restart `pipy` to reload
  them), and the session keeps its model even if the reloaded model list
  no longer has it.

### Copy, session, hotkeys, changelog, thinking and scoped models (DE44zm)

On plain `pipy` these built-ins act as in the ordinary editor, and the
line mode runs them as the ordinary line REPL does:

- `/hotkeys` shows the ordinary keyboard shortcuts, your
  `keybindings.json` overrides included (the editor reads the same
  bindings), and `/changelog` the shipped changelog.
- `/copy` copies the last assistant answer stored in the session (also
  after a reopen, before any new prompt) through the ordinary clipboard
  path.
- `/session` shows the ordinary `Session Info` block: the session's name,
  its file (`In-memory` for `--no-session`), its ID, the message counts,
  the tokens and cost of its stored answers by model and the re-billed
  cache. A `--no-session` session shows its conversation number as the
  ID; a migrated session counts its native file as the ordinary
  `/session` does, then what the store added.
- `/thinking <level>` sets the thinking level, a bare `/thinking` opens
  the ordinary selector (its save key also saves `defaultThinkingLevel`;
  line mode prints the level). Like Shift+Tab it is stored with the
  session and takes effect from the next run on; a reopen and a run
  resumed after a crash use it.
- `/scoped-models` opens the ordinary scope selector (line mode lists the
  patterns and the cycle set); `/scoped-models <patterns>` and `clear`
  save the `enabledModels` setting, and `next` and `prev` switch the
  session's model like Ctrl+P and Shift+Ctrl+P.

Before the first prompt of a session started without a model, `/copy`
has nothing to copy, `/session` answers that nothing is stored yet, and a
`/thinking` level is the one the first prompt's store opens with. The
remaining differences are in the
[DE44zm work order](specs/2026-12-09-durable-de44-slices.md).

### Shell lines (DE44zl)

On plain `pipy` (editor and line mode) a `!` line runs as in the ordinary
terminal and the model sees its result from the next request on; `!!`
runs it and keeps it from the model.

```bash
PIPY_DURABLE_DEFAULT=1 pipy
# !git status        the next prompt's request carries "Ran `git status` ..."
# !!make test        shown (and kept in the store) but never sent
pipy "!ls"           # a positional ! line runs as the first typed line
```

- The command runs in the workspace with the ordinary shell, environment
  and output limits (the last 2000 lines / 50 KB, the full output in a
  temp file), after the extensions' `user_bash` hooks (which may block
  it, change it, keep it from the model or answer it themselves). Its
  output streams while it runs; Escape or Ctrl+C in the editor (Ctrl+C in
  line mode, where the ordinary 10-minute deadline also applies) kills
  its process group, and the result shows `(cancelled)`.
- The result is stored before it is shown: the `$ command` row, its
  output and `(exit N)` or `(cancelled)` are drawn from the stored
  record, also after a reopen (line mode prints only the status lines,
  as the ordinary line mode, since the output already streamed). A `!`
  record is the user message the ordinary loop appends (``Ran `…` ``, the
  output, the exit code), which every later request carries, a clone
  copies and a migrated session's reverse migration writes back to its
  native file; a compaction may start what it keeps at it, as Pi's. A
  `!!` record is the display-only record RPC `bash` writes (it stays out
  of every request and of a reverse migration).
- A line typed while a run executes runs when the run ends. If the
  process is killed while the command runs or before its record is
  stored, the reopened session shows and sends nothing of it (the
  command may have had its effects); once stored it is shown and sent
  exactly once.
- Before a session without a model has its store (DE44zk) a shell line
  answers that nothing is stored yet and does not run; on a migrated
  store whose imported history cannot be seeded it shows the read-only
  notice and does not run. A command that could not start shows the
  ordinary error and stores nothing. `pipy durable tui` keeps its notice
  for shell lines.

The decisions, differences and limits are in the
[DE44zl work order](specs/2026-12-09-durable-de44-slices.md).

## Not yet

Each item names the durable capability it waits for; the
[DE42u follow-ups](specs/2026-12-09-durable-de42-followups.md) cut the
ones whose capability exists into slices.

- Running an authorized retry from the TUI (it needs the nonce; see above).
- Subagent tool calls in the product: the product does not install the
  opt-in `subagent` extension (DE31e decision 53); a store whose runs made
  one shows the call's row naming its child, not the child's own
  transcript under it.
- Switching to another existing conversation from `/tree` (this needs a
  product call to bind an existing conversation), a session picker in
  `pipy durable tui` (it opens one exact path; plain `pipy -r` has the
  two-kind picker since DE44f), slash commands
  other than `/compact [instructions]` (DE29h: the product's `compact()`,
  its outcome shown as one notice or error line; the summary is not
  painted), `/fork`, `/clone` and `/tree` (above), `/trust` on plain
  `pipy` (DE44u), `/model`, `/login`, `/logout`, `/settings` on plain
  `pipy` (DE44zk), `/export`, `/share`, `/import` and `/reload` on plain
  `pipy` (DE44zn), `/copy`, `/session`, `/hotkeys`, `/changelog`,
  `/thinking` and `/scoped-models` on plain `pipy` (DE44zm), and `!` shell
  lines (DE42u3; plain `pipy` runs them since DE44zl). Any other line starting with `/` or `!` (other than `/quit` and `/exit`)
  shows a notice and is never sent to the model. In `pipy durable tui` only
  Ctrl+O (expand tool output) of the editor hotkeys works; model and thinking
  hotkeys show a notice there, since the store keeps the profile it was
  started with (plain `pipy` takes them since DE44zk).
- The `Elapsed` time of a running `bash` row (the stored progress has no
  start time); tool progress is drawn (DE42t, above), streamed answers
  since DE44s.
- The imported history of a migrated store whose history cannot be
  seeded losslessly: it opens read-only, every prompt is answered with a
  notice naming the reason, nothing is committed, and the imported branch
  is not painted. A seedable one is painted since DE44f (above); its
  first prompt runs on the imported branch, seeded as the model context
  exactly as the ordinary loop would send it
  ([seeding](durable-legacy-migration.md#seeding-the-imported-history)).
  The read-only viewer paints it too since DE44j, read once at connect (a
  viewer opened before the migration is activated shows it after a
  reopen).

## Evidence

`tests/durable/test_ordinary_tui.py` (DE44f) runs plain `pipy` in a real
PTY with a private HOME, config, theme, session root and lock directory:
under `1` a new store, SIGKILL while prompt A's provider request is in
flight, `-c` under `0` resumes A once and answers prompt B (`/clone` shows
its notice, the terminal mode is restored on EOF), then `-r` under `1`
picks the store in the picker and paints both runs once without a request;
`--session` with a migrated session's frozen tree paints its imported
branch once above the first prompt, before and after seeding. In process
it covers the selection under both values, Memory, every refusal by name
before any session file, the picker's two kinds, a picked legacy tree
handed to the ordinary TUI and a cancelled picker, and the imported-history
read (no write before seeding, the seed entry after it, a clone).

`tests/durable/test_ordinary_line.py` (DE44w) runs the line mode in
process on Memory, on a new SQLite store and on the same store reopened
with `-c` under `0` (answers on stdout, the second request carrying the
first exchange, nothing printed twice), with piped prompts under `auto`,
the commands, an initial prompt, Ctrl+C at the prompt and Ctrl+C during a
run (`Operation aborted`, the next prompt runs), and compares the startup
refusal of `readline`, `slash-menu` and `prompt-toolkit` without a
terminal with the ordinary route's. In a real PTY `--input-runtime plain`
is killed with SIGKILL while prompt A's request is in flight; `-c` under
`0` resumes A once, answers B, ends on EOF with exit code 0 and leaves
the terminal mode untouched.

`tests/durable/test_tui_busy_stream.py` (DE44s) runs plain `pipy` in a
real PTY on SQLite and on Memory (`--no-session`): the streamed thinking
and text on screen before anything is committed, a steer and a follow-up
shown as the queue and placed at the final boundary, every row once
(also after `-c`), Alt+Up and Escape restoring the queue into the editor,
a SIGKILL after a steer was queued and the partial stored (the reopen
paints the partial once, answers, places the steer), and a retried
stream that leaves exactly the committed rows.

`tests/durable/test_tui_trust.py` (DE44u) runs plain `pipy` in a real
PTY: the startup question answered `Trust` on a new SQLite store (the
project's `APPEND_SYSTEM.md` is sent, the decision saved) and `-c`
reopening it without asking; `Do not trust` on Memory with the warning,
then `/trust` saving `Trust` for the next start; a global extension's
`project_trust` hook asking through the terminal's UI, its remembered
decision saved and the extension activated once. In process it counts
one activation on the terminal (SQLite, reopened SQLite, Memory), print,
JSON and RPC routes and after a refusal of the binding.

`tests/durable/test_tui_process.py` runs the DE42 process acceptance in a
real PTY with a private HOME, config, theme, session root, store and effects
database: SIGKILL during an unsafe tool call after its effect, reopen, one
uncertain result under the original call, an unchanged effect count, a second
prompt as a distinct run in the same conversation, a clean EOF with the
terminal mode restored, and a further reopen that shows both runs once and
runs nothing. On a migrated store the first prompt sends the imported
branch as a real ordinary run on the same tree sends it, and a branch that
cannot be seeded shows its reason and commits nothing.
`tests/durable/test_tui_step5.py` runs step 5 where the durable side
supports it: a retry of prompt A authorized after prompt B answered (the
waiting-retry notice, no admitted prompt, then A's retry answer painted once
on A's run with nothing run on reopen), and SIGKILL after a streamed partial
was stored (one aborted partial, one answer, a second reopen runs nothing).
`tests/durable/test_tui_transcript.py` covers the transcript feed on Memory
and SQLite. `tests/durable/test_tui_forks.py` (DE42u1) covers forked stores
on Memory and SQLite (inherited history once, then the fork's own rows; a
fork at an entry and a fork of a fork; recorded `!` commands before and
after the fork at their place; the reopen and the read-only viewer feed)
and runs a PTY case: prompt A, `/clone`, prompt B answered on the fork with
A in its request, a clean EOF, then a reopen that paints A and B once and
sends nothing. `tests/durable/test_tui_tree.py` covers the fork picker
on Memory and SQLite, an imported seed as the fork point, paginated child
listings, and a PTY edit whose provider request contains the chosen prefix.
`tests/durable/test_tui_running_tools.py` (DE42t) covers running
rows on Memory and SQLite (progress replacing the row's output, a reopen
painting the running row once, a parallel round in call order (one running
slot synthetic: the scheduler ran the fixture's calls one at a time), a
`codemode` call's nested call, a subagent call's child, the writer feed's
watch) and runs a PTY case: SIGKILL of the TUI while a slow tool runs, one
reopen that paints the stored running row, reruns the replay-safe call in
the same row and shows one result and one answer.
`tests/durable/test_tui_abort.py` presses Escape in a PTY while the
provider request runs (its cancel token is cancelled, `Operation aborted`
is drawn once, the next prompt answers), while a tool runs (its cancel
event is set, one call, the next prompt answers) and while `/compact`
summarizes (`Compaction cancelled`, the compaction task `aborted`), and
covers a repeated Escape, an Escape before the run started and a
refused abort without a PTY and the
aborted run's line on Memory and SQLite, live and reopened.
`tests/durable/test_durable_viewer_modes.py` runs the read-only
TUI in a PTY beside a writer process blocked in a tool call: no typed line
is sent, the writer's SIGKILL leaves the store and its WAL unchanged, and the
next writer's recovery is painted once.

[Work order and acceptance](specs/2026-12-01-durable-tui-path.md) ·
[Headless CLI](durable-headless.md) ·
[Native session migration](durable-legacy-migration.md)
