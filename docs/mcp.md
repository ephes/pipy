# MCP

pipy connects to [Model Context Protocol](https://modelcontextprotocol.io)
servers over stdio or streamable HTTP and makes their tools and resources
available to the model and to codemode scripts. The servers are listed in
`mcp.json`, in the format other MCP clients use.

[Quick setup](#quick-setup) gets a server running. After it, this page
covers:

- [the configuration](#configure-servers) and
  [taking it over from another client](#migrate-configuration-from-another-client);
- [`/mcp` and what else looks after the servers of a session](#manage-servers-in-a-session),
  including [what to do when a server does not connect](#diagnose-connection-problems);
- the [`pipy mcp` commands](#the-pipy-mcp-commands) for the shell;
- [signing in with OAuth](#authenticate-with-oauth);
- how the model reaches a server's tools:
  [exposure](#control-tool-exposure), [tool search](#tool-search),
  [resources](#use-resources) and [permissions](#permissions);
- [extensions and the Python SDK](#extensions-and-sdk).

The rest is reference: what pipy does with a
[connection](#server-connections) and with a server's
[tools](#server-tools), [conformance](#conformance) with the MCP
specification, [what pipy does not support](#what-pipy-does-not-support),
and the [library](#what-exists-as-a-library). Where pipy behaves differently
from Pi, the section says so under "Different from Pi" or "Differences from
Pi".

## Quick setup

Add a server from the shell and check that it connects:

```bash
pipy mcp add filesystem --exposure direct -- npx -y @modelcontextprotocol/server-filesystem .
pipy mcp list
```

With `-l` the server goes into the project's `.pipy/mcp.json`; a value such
as `${TOOLS_KEY}` is kept as written and read from the environment when the
server starts:

```bash
pipy mcp add -l tools --env API_KEY='${TOOLS_KEY}' -- uvx tools-mcp
```

A server reached over HTTP is added with `--url`. A key it wants goes into a
header, here read from the environment variable `DOCS_TOKEN` at each connect:

```bash
pipy mcp add docs --url https://example.com/mcp --bearer-token-env-var DOCS_TOKEN
```

See [the `pipy mcp` commands](#the-pipy-mcp-commands); `pipy mcp add` prints
the file it wrote. Or write the servers yourself into `mcp.json` in the
config home, or into `.pipy/mcp.json` of a trusted project. The config home
is `$PIPY_CONFIG_HOME` when that is set, else `$XDG_CONFIG_HOME/pipy`, else
`~/.pipy` when that directory exists, else `~/.config/pipy`:

```json
{
  "mcpServers": {
    "filesystem": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "."],
      "exposure": "direct"
    }
  }
}
```

Start pipy. Every enabled server starts connecting in the background, and
pipy waits for a server only when its tools are needed (see
[waiting for servers](#waiting-for-servers)). When a server connects, its
tools are registered as
`mcp__<server>__<tool>`, here for example `mcp__filesystem__read_file`. The
files are read when the session starts and again on
[`/reload`](#reloading): run it after changing them.
When the session ends, pipy closes every server and waits until its process
is gone, also for a server that was still starting.

How the tools are reached depends on the server's `exposure` and the
per-tool `toolExposure`, see [control tool exposure](#control-tool-exposure).
Inside a session, [`/mcp`](#the-mcp-command) shows the servers; in the
terminal it also signs in, reconnects, changes the exposure and enables or
disables a server.

## Configure servers

User-level servers are in `mcp.json` in the config home (`PIPY_CONFIG_HOME`,
then `${XDG_CONFIG_HOME}/pipy`, then `~/.pipy` when it exists, then
`~/.config/pipy`), project
servers in `.pipy/mcp.json`. The project file is loaded only for a
[trusted project](settings-config.md#project-trust-complete-runtime-track-shipped).
A missing file is not an error. A project entry replaces a user-level entry
with the same name.

A project entry without `command`, `url` and `type` overrides only `enabled`,
`exposure` and `toolExposure` of the user-level server with the same name and
keeps the rest, including `env`, `headers`, `oauth` and `auth`. For example,
this turns off a user-level server in one project:

```json
{
  "mcpServers": {
    "internal-tools": { "enabled": false }
  }
}
```

The format matches other MCP clients:

```json
{
  "mcpServers": {
    "filesystem": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "."]
    },
    "docs": {
      "url": "https://example.com/mcp",
      "headers": { "Authorization": "Bearer ${DOCS_TOKEN}" },
      "description": "Search and read the product documentation"
    }
  }
}
```

Stdio servers use `command`, `args` (an array of strings), `env` (names to
strings) and `cwd`. HTTP servers use `url`, `headers` (names to strings) and
`oauth`. The legacy SSE transport is not supported.

Both server types accept:

- `timeout`: a positive number of seconds.
- `enabled: false`: keep the entry without connecting to it. A disabled
  server stays in the loaded list.
- `exposure` and `toolExposure`: how the server's tools reach the model, see
  the rules below.
- `description`: what the server offers, in a sentence.

The top-level key `autoEnableCodemode` (a boolean, default true) says whether
the codemode tool is activated for a server with `codemode` exposure, see
[control tool exposure](#control-tool-exposure). A project value overrides
the user-level one.

The loader checks types and keeps the values as written. What the fields do
when a server is connected is described under
[server connections](#server-connections).

### Configuration rules

- Server names may contain only letters, digits, `_` and `-`. The namespace
  of a server's tools is `mcp__<server>` with `-` written as `_`, so two names
  that differ only in `-` and `_` conflict and the later one is rejected:
  `server "<a>" conflicts with "<b>"`.
- `type` is optional. A `command` selects stdio and a `url` selects streamable
  HTTP. When present, `type` must be `stdio` (with `command`), or `http` or
  `streamable-http` (with `url`).
- `sse` is rejected. Servers that document an SSE endpoint often also provide
  streamable HTTP, commonly at `/mcp` instead of `/sse`.
- `command` is one executable and `args` contains its arguments. It is not a
  shell command string.
- `url` must be an `http` or `https` URL.
- `exposure` is `codemode` (the default), `deferred`, `direct` or `hidden`.
  `codemode-deferred` is accepted as another name for `codemode`.
- `toolExposure` maps tool names to exposures. An exact name wins; otherwise
  the first key containing `*` that matches, in the order written; otherwise
  the server's `exposure`. `*` matches any characters and every other
  character is literal.
- A project entry cannot set `auth`, and a project override can set only
  `enabled`, `exposure` and `toolExposure`. An override needs a user-level
  server of that name.
- `oauth` is checked as far as it can be without a server: `clientId`,
  `clientSecret` and `scope` are strings, `clientName` is a non-empty string,
  `callbackPort` is 1 to 65535, `callbackUrl` is an `http` URL on `localhost`,
  `127.0.0.1` or `[::1]` without query or fragment whose port, when it has
  one, equals `callbackPort`, `authServerMetadataUrl` is `https` or `http` on
  a loopback host, and `clientRegistration` is `dcr` or `cimd`. `cimd` cannot
  be combined with `clientId` or `clientName` and requires
  `clientMetadataBaseUrl`, an `https` URL without query or fragment; a
  `callbackUrl` set with it must be on `localhost` or `127.0.0.1` with path
  `/callback` once dot segments are removed, as in Pi (`/a/../callback` and
  `/%2e/callback` are that path). What the settings do is described under
  [OAuth settings](#oauth-settings).
- `auth` needs a non-empty `provider` and a server URL that is `https`, or
  `http` on a loopback host. What it does is described under
  [a provider's token](#a-providers-token).
- An invalid entry is reported as `<path>: <reason>` and skipped. The other
  entries, and the other file, still load. A file that is not JSON, or whose
  top level or `mcpServers` is not an object, is reported as a whole.

The library can also change a file: set one server's `enabled` or `exposure`,
add a server, or remove one. An edit keeps all other content and the file's
indentation. [`pipy mcp add` and `pipy mcp remove`](#the-pipy-mcp-commands)
use the last two, and [the `/mcp` manager](#the-mcp-manager) sets `enabled`
and `exposure`.

Differences from Pi in the configuration:

- pipy reads URLs as Pi's URL parser does (`http:example.com`, backslashes,
  percent-escapes in the host, IPv4 addresses such as `127.1` or
  `0x7f.0.0.1`, which are `127.0.0.1`, and hosts with non-ASCII letters,
  which are written in punycode: `faß.de` is `xn--fa-hia.de`). The Unicode
  tables are those of the `idna` package and of Python, not Node's, so a
  character from a recent Unicode version may be accepted by one and
  refused by the other. A non-ASCII host longer than 1024 characters is
  refused.
- `oauth.clientMetadataBaseUrl` exists only in pipy. Pi serves its Client ID
  Metadata Documents from its own site; pipy has no such document, so `cimd`
  needs the address where you host one, see
  [OAuth settings](#oauth-settings).
- JSON error messages are Python's.
- A whole-number `oauth.callbackPort` written as `8080.0` is accepted.

## Migrate configuration from another client

Move the converted entry under `mcpServers` in `mcp.json`, then run
`pipy mcp list` to check it.

| Client | Conversion |
| --- | --- |
| Claude Desktop, Claude Code or Cursor | Copy the existing `mcpServers` entry. |
| VS Code | Move an entry from the top-level `servers` object and replace `${input:...}` prompts with `${NAME}` environment variables. |
| Codex | Convert the `[mcp_servers.<name>]` TOML fields such as `command`, `args`, `env` and `url` to JSON. |
| OpenCode | Convert `"type": "local"` to a stdio entry: split its `command` array into `command` and `args`, rename `environment` to `env`, and replace `{env:NAME}` with `${NAME}`. Convert `"type": "remote"` to an entry with `url`. |
| Pi | Copy `~/.pi/agent/mcp.json` to `mcp.json` in pipy's config home, and a project's `.pi/mcp.json` to `.pipy/mcp.json`. The format is the same. |

Coming from Pi, two things do not carry over. pipy keeps its own
credentials, so sign in to each OAuth server again. And an entry with
`"clientRegistration": "cimd"` also needs `clientMetadataBaseUrl`, see
[OAuth settings](#oauth-settings).

An entry for the legacy SSE transport (`"type": "sse"`) is rejected in every
case. Such a server often offers streamable HTTP as well, commonly at `/mcp`
instead of `/sse`.

## Manage servers in a session

In a session, [`/mcp`](#the-mcp-command) shows the servers. In the terminal
it opens [a manager](#the-mcp-manager) that also changes them: it signs in
and out, reconnects, enables or disables a server and changes its exposure.
`/mcp login`, `/mcp logout` and `/mcp reconnect` do those three directly,
also where there is no terminal UI. After startup pipy
[reports once](#startup-report) what needs you, [`/reload`](#reloading)
reads the `mcp.json` files again, and MCP can be
[turned off](#turning-mcp-off) for a run or for good.

### The `/mcp` command

In the terminal, `/mcp` opens [the manager](#the-mcp-manager), where you see
every server and sign in, reconnect, enable or disable one, look at its
tools and change its exposure.

Where pipy has no terminal UI, `/mcp` prints one line per configured server,
after the servers that started with the session have connected or failed:

```text
docs: connected, 2 tools (direct)
search: failed (codemode)
    [Errno 2] No such file or directory: 'no-such-command'
files: disconnected, reconnects on next call (codemode)
    Connection closed
old: disabled (codemode)
config error: /home/me/.pipy/mcp.json: server "sse": legacy SSE transport is not supported; use the streamable HTTP URL
```

Each line is `<name>: <state> (<exposure>)`. A connected server also shows
how many tools it offers. The whole error of a server that is not connected
follows its line, indented. The states are `connected`, `connecting`,
`failed`, `disconnected, reconnects on next call`, `disabled`, `starting`
(enabled, and its previous connection is still closing) and `closed`. After
the servers come the errors of the `mcp.json` files, and one `overridden:`
line per [server an extension registered](#servers-from-extensions) under a
name that `mcp.json` has. Without any server pipy
prints `No MCP servers configured. Add them to <config home>/mcp.json or
.pipy/mcp.json.`

`/mcp reconnect [server]` closes a server's connection and connects again,
which also starts a stdio server's process again. It answers `Reconnected to
MCP server "<name>" (<state>).` or with the error of the failed connect.
Without a name pipy takes the only enabled server; with several, the only one
that is failed or disconnected; otherwise it asks you to choose one, in the
terminal or through an RPC client's `select` request, and does nothing
where it cannot ask. A disabled server cannot be
reconnected (`No enabled MCP server to reconnect.`), and an unknown name
gives `No MCP server named "<name>".`

`/mcp login [server]` signs in to a server that
[uses OAuth](#sign-in-with-oauth). It opens the manager's
[sign-in screen](#signing-in-from-the-manager), which shows the
authorization URL, opens the URL in your browser and waits until the browser
came back or you pasted the redirect URL. Then it connects the server,
closes the screen and answers `Signed in to MCP server "<name>" (<n>
tools).`; the server's tools are available from the next prompt on. When a
stored refresh token is enough, no browser is opened. Escape cancels the
sign-in at any moment (`Sign-in cancelled.`), as does the end of the
session. A failure is reported as `Sign-in failed: <error>`, and a connect
that fails after the sign-in as `Signed in, but <error>`.

Login needs somebody who can open the URL. For an
[RPC client](automation-rpc.md#extension-ui-requestresponse-channel) pipy
sends the URL as a notice (`Sign in to MCP server "<name>" in your
browser:` and the URL on the next line), opens the browser, and then asks
with an `input` request for the redirect URL (`Waiting for sign-in to
"<name>". If the browser cannot reach this machine, paste the URL it was
redirected to.`). The request ends unanswered when the browser comes back
first; an answer of `cancelled` or the end of the client's input cancels
the sign-in. In print and JSON mode nobody can be asked, and login answers
`Signing in to MCP server "<name>" requires interactive mode.`

`/mcp logout [server]` deletes the server's stored credentials and closes
its connection: `Signed out of MCP server "<name>".`, or `No stored
credentials for MCP server "<name>".` The server then needs a sign-in.

Without a name, login and logout take the only enabled server that uses
OAuth; with several, the only one that needs a sign-in; otherwise they ask.
When no enabled server uses OAuth they answer `No enabled MCP server uses
OAuth. Only HTTP servers without an Authorization header do.` Anything else
prints
`Usage: /mcp, /mcp login [server], /mcp logout [server], /mcp reconnect
[server]`.

In the terminal, `/mcp ` completes the three actions and then the servers
the action can name, with their state: after `reconnect` the enabled servers,
after `login` and `logout` those that use OAuth.

The three subcommands, and `/mcp` where it prints the status, wait for the
servers that are still connecting from the start of the session; the manager
does not. Escape ends that wait: `/mcp` then prints the servers as they
are, and a subcommand is not run (`MCP servers are still connecting; /mcp
reconnect was not run.`). Escape during a reconnect or a logout stops the
waiting only; it goes on, and `/mcp` shows how it ended. Escape during a
login cancels the sign-in.

Different from Pi:

- `/mcp` also runs as the prompt of `--print` and `--mode json` and as an
  RPC client's `prompt`, and starts no run there (see
  [Commands in a prompt](automation-rpc.md#commands-in-a-prompt)). An RPC
  client gets the status and every other message of the command as `notify`
  requests, as in Pi. Print and JSON mode show nothing, as in Pi, also not
  that a login needs interactive mode.
- For a line typed into a session, a prompt template or custom command
  named `mcp` takes the place of the command, as does an extension command
  of that name. In Pi only an extension command does, and that is also
  pipy's order for a prompt of `--print`, `--mode json` and RPC mode, where
  `/mcp` comes before the templates. An extension command also
  [replaces the built-in MCP support](#replace-the-built-in-mcp-support).
- Pi's command cannot be interrupted; the Escape rules above are pipy's.
- With MCP [turned off](#turning-mcp-off) there is no `/mcp` command.

### The `/mcp` manager

`/mcp` in the terminal opens at once, also while servers are still
connecting, and stands in place of the editor until you close it. It lists
every configured server, disabled ones too:

```text
 MCP servers

→ issues                          needs sign-in · direct · global
  search                          failed: [Errno 2] No such file or directory: 'no-such-command' · codemode · project
  docs                            connected · 2 tools · codemode · global, project override
  old                             disabled · codemode · global

 enter manage • escape/ctrl+c close
```

Each row is the server's state, its exposure and where it is configured:
`global` (the `mcp.json` in the config home), `project`, or `global, project
override` for a user-level server that the project's `mcp.json` overrides.
Servers that need you come first: those that need a sign-in, then failed,
disconnected, starting or connecting, connected and disabled ones, each
group by name. The errors of the `mcp.json` files are shown above the list
as `config: <error>`. Without any server the manager says where to add
them. The list follows the servers while it is open: a server that connects
or fails changes its row, and the selected server stays selected.

Up and Down move, Enter opens the selected server, and Escape or Ctrl+C
closes the manager; in a server's menu they go back to the list. Every
screen names both keys with what they do.

A server's menu shows its URL or command line, the file that configures it
(and the project file that overrides it), its state, what the last action
said if it failed, and the whole error of a server that is not connected,
with the end of a stdio server's stderr. Below are the actions its state
allows:

| Action | Offered for | What it does |
| --- | --- | --- |
| `Sign in` | a server that needs a sign-in | Opens the [sign-in screen](#signing-in-from-the-manager). |
| `Tools` | a connected server | Lists its tools with the first line of their description, and `[<exposure>]` in front of a tool whose `toolExposure` differs from the server's exposure. Above the list is what the server's exposure means. |
| `Reconnect` | a connected, failed or disconnected server and one that needs a sign-in | Closes the connection and connects again. |
| `Sign out` | a connected server that uses OAuth | Deletes its stored credentials; the server then needs a sign-in. |
| `Exposure` | every enabled server | Offers `codemode`, `deferred` and `direct` with what they mean, the current one marked. Enter saves the choice, and the server's tools are registered again with it at once. |
| `Disable`, `Enable` | an enabled, a disabled server | Saves `enabled` and closes or opens the connection. |
| `Disable in this project`, `Enable in this project` | a user-level server without a project override, in a trusted project | Saves the change as an override in the project's `.pipy/mcp.json`. From then on the server's changes go to that override. |

Each of the last three rows says where the change is saved: `saved to the
global mcp.json`, `saved to the project mcp.json`. A change that cannot be
saved is not made, and the menu shows why (`Could not update <file>:
<reason>`).

Enabling, disabling and reconnecting do not hold the manager: the menu comes
back at once and its `State:` line follows the server while it connects or
closes. You can go back to the list, open another server or close the
manager meanwhile. A server that finishes connecting after the manager was
closed gets `codemode` or `tool_search` activated, when its exposure needs
one, before the next prompt runs.

A screen that is taller than the terminal keeps its controls on the screen:
a long error or URL is shown through a window, with a line such as
`… lines 1-9 of 26, pageup/pagedown to scroll`, and a long list shows fewer
servers at a time. PageUp and PageDown move the window by its height.
[`pipy mcp list`](#list) in a shell prints a server's whole error.

#### Signing in from the manager

`Sign in`, and `/mcp login` in the terminal, show the sign-in screen. First
it says `Contacting the authorization server…`. Then it shows the
authorization URL, which pipy also opens in your browser, and an input:

```text
 Sign in to issues

 Approve access in your browser. If it did not open, visit:
 https://auth.example.com/authorize?response_type=code&client_id=…
 Cmd+click to open • ctrl+x to copy

 If the browser runs on another machine, paste the URL it was redirected to:
>

 enter submit • escape/ctrl+c cancel
```

When the browser comes back to this machine the sign-in goes on by itself.
When it cannot reach this machine, over SSH for example, copy the URL from
the address bar of the page the browser ended on (it starts with
`http://127.0.0.1:`), paste it into the input and press Enter; an empty
input is not submitted. The URL and the `Cmd+click to open` hint
(`Ctrl+click` outside macOS) are terminal hyperlinks (OSC 8) to the
authorization URL, so a terminal that supports them opens it on a click
even when it wraps. Ctrl+X (the key bound to `app.message.copy` in
[`keybindings.json`](keybindings.md)) copies the authorization URL to the
clipboard, for a URL too long to select in the terminal. While the server
is connected again the screen says `Connecting…`. Escape or Ctrl+C cancels
the sign-in at each of these steps and closes the screen at once.
`Connecting…` covers two things: the exchange of the browser's answer for
tokens, and then the new connection to the server. Cancelling during the
exchange stores nothing. Once the tokens are stored, cancelling only stops
the waiting: the server still connects, and its state shows how that ended.
In the manager the outcome is shown in
the server's menu (`Sign-in cancelled.`, `Sign-in failed: <error>`, or the
connected state).

Different from Pi in the manager:

- An authorization URL that is not printable ASCII (or is longer than 4096
  characters) is shown as plain text, without a link and without the click
  hint. Pi links every URL.
- The click hint and the copy hint are shown with the URL, so a screen
  taller than the terminal scrolls them with it.
- `app.message.copy` copies only the sign-in URL in pipy. In Pi the same
  key also copies messages in the editor and in `/tree`.
- The title of a screen is not bold, and the note after a copy has no colour
  of its own.
- The pasted URL is edited with the keys of pipy's selector input:
  Backspace, Left and Right, Home and End, Ctrl+U and Ctrl+K.
- Pi's screen scrolls with the terminal when it is taller than the window.
  pipy shows the text above the controls through a window that PageUp and
  PageDown scroll instead, as described above.
- In Pi the cancel key does nothing while the server is connected again
  after the tokens were stored; in pipy it ends the waiting.
- A `Sign out` that cannot delete the credentials (the credentials file
  cannot be read or written) is shown in the server's menu as `Could not
  sign out of MCP server "<name>": <reason>`.

### Startup report

When every server that started with the session has connected or failed,
pipy reports what needs you, once, as one warning:

```text
MCP servers need attention:
  config: /home/me/.pipy/mcp.json: server "old": legacy SSE transport is not supported; use the streamable HTTP URL
  search: failed: [Errno 2] No such file or directory: 'no-such-command'
Run /mcp to fix.
```

There is one `config:` line per error in an `mcp.json` and one line per
server that failed (with the first line of its error) or needs a sign-in
(`<name>: needs sign-in`). Nothing is shown when there is nothing to report.
[`/mcp`](#the-mcp-command) shows every server with its whole error. After
correcting `mcp.json`, run `/reload`.

The report and the other warnings on this page are shown while the session
waits for input: in the terminal while the editor waits for your next
message, and in [RPC mode](automation-rpc.md) as a `notify` request while no
command runs. One that arises while a prompt runs is shown when the run has
ended. A one-shot run (`--print`, `--mode json`) has no UI and drops them,
as Pi does, and a product session of the [SDK](sdk.md) hands them on when
the next prompt is submitted. Pi shows them at once, also during a run.

Two more cases are reported, each once:

- `MCP tool "<server>/<tool>" is not available: <reason>` for a tool pipy
  cannot declare, which is one whose input schema is not an object. The
  server's other tools are registered. Pi registers such a tool as it is.
- `MCP tool "<name>" is not available: another tool has that name` when a
  built-in or extension tool already has the name an MCP tool would get. The
  MCP tool never replaces the other tool.

Log messages a server sends are in `mcp.log`, see [server log](#server-log).

### Reloading

Run `/reload` after you added, removed or changed a server outside the
session. It closes every connection, reads the `mcp.json` files and the
[`builtin:mcp` setting](#turning-mcp-off) again and starts the servers they
name now, as at the start of a session:

- A server that is no longer configured is closed and its tools are gone. A
  new server connects. Every other server is started again too, with its
  entry as it is now; a stdio server gets a new process.
- `/reload` returns when the old connections are closed. The servers connect
  in the background, the [startup report](#startup-report) is made again, and
  the next prompt [waits](#waiting-for-servers) for the servers with `direct`
  tools like a first prompt.
- A tool that `tool_search` loaded, or that was declared for another
  reason, is declared again when its server has connected before the next
  prompt starts, and so is an extension tool that the reloaded extensions
  register before then, also in a `before_agent_start` handler. A tool
  that registers later is not: it is registered like a new tool, so a
  `direct` tool is declared anyway and a `codemode` or `deferred` tool has
  to be loaded again. The same holds after `/tree` to an entry that
  declares a tool that is not registered now (its server is still
  connecting) or that is `hidden` (its server is disabled, or no server
  offers resources any more).
- When `/reload` keeps the previous extensions because the new ones were
  refused (`pipy: keeping the previous extensions.`), it also keeps the
  servers as they are and does not use the `mcp.json` it read.

Another session in the same run, by `/new`, `/resume`, `/fork`, `/clone`
or `/import` (and the RPC and SDK operations that do the same), closes the
servers and starts them again from the `mcp.json` files in the same way.
What differs from `/reload`:

- The new session starts from the configured tools (`--tools`,
  `--exclude-tools`, `defaultTools`), as a new Pi session does. No tool of a
  server is declared again for it: a tool that `tool_search` loaded has to
  be loaded again, a `direct` tool is declared once its server has
  connected, and `codemode` or `tool_search` is on again only when the
  configuration or the new servers ask for it. A selection an extension
  made is gone as well.
- The extensions get `session_shutdown` and then `session_start`, with
  `reason` `new`, `resume` (also `/import`) or `fork` (also `/clone`).
- A change made in [`/mcp`](#the-mcp-command) to a server an extension
  registered applied to the old session only; the new one starts from the
  registration.
- The servers the extensions registered after they loaded (from a
  `session_start` handler, a command or a tool) are gone, as in Pi's new
  runtime, which loads the extensions again: the new session starts the
  servers registered in `activate(api)`, and those its `session_start`
  handlers register connect at once.
- The switch returns when the old connections are closed. A switch that an
  extension refuses keeps the servers.

Different from Pi:

- Pi's reload is not undone when an extension fails to load, so its servers
  restart in every case.
- While `/reload` decides whether the new extensions are accepted, a change
  of a running server's tools waits; it is registered afterwards, or dropped
  when the servers are replaced.

### Turning MCP off

- `pipy --no-mcp` turns MCP off for one run: no `mcp.json` is read, no server
  connects and there are no MCP tools.
- `"extensions": ["-builtin:mcp"]` in the [settings](settings.md) turns it off
  until you remove the entry; so does a `!` glob that matches it, such as
  `!builtin:*`, Pi's `!**/builtin:mcp` (a `**/` also matches no
  directory), `!builtin:{mcp,codemode}` or `!builtin:+(mcp|codemode)`,
  unless a `+builtin:mcp` entry turns it on again. The globs are read as
  Pi's minimatch reads them
  ([decision](decisions/2026-10-15-minimatch-globs.md)). A
  `+builtin:mcp`, `-builtin:mcp` or matching `!` entry in the settings of a
  trusted project decides over the user-level entries.
  `pipy config disable builtin mcp` and `pipy config enable builtin mcp`
  write the entry (with `--scope project` into the project's settings), and
  `pipy config list` shows the state under `built-in`.
  `pipy config inherit builtin mcp` puts a project back to the user-level
  entries, as the inherit state of Pi's config list does: it removes the
  project's `+`, `-` and `!` entries that name `builtin:mcp` (also as
  `./builtin:mcp` or by the path relative to `.pipy`) and a bare
  `builtin:mcp`. A `!` glob that matches it without naming it, such as
  `!builtin:*`, stays and still decides. `inherit` always writes the
  project's settings; it has no global form.
- `--no-extensions` turns MCP off as well. `--extension builtin:mcp` turns it
  on for the run, also against the settings entry and `--no-extensions`:
  `pipy -ne -e builtin:mcp` runs without extensions and with MCP.
  `--no-mcp` wins over it.

`/reload` reads the settings entry again, so MCP can be turned off and on
in a running session; the flags hold for the whole run.

With MCP off, pipy does not turn on `codemode` or `tool_search` and reports
nothing about `mcp.json`.

`codemode` and `tool_search` are built-in extensions too, named
`builtin:codemode` and `builtin:tool-search`, and the same entries and flags
apply to them: `"extensions": ["-builtin:tool-search"]` or
`pipy config disable builtin tool-search` removes the `tool_search` tool, so
MCP cannot turn it on for `deferred` servers (pipy then warns that their
tools cannot be called), and `--no-extensions` removes both tools unless
`--extension builtin:codemode` or `--extension builtin:tool-search` loads
them again. `--no-mcp` concerns MCP alone. `/reload` reads these entries
again as well. Pi's `builtin:llama.cpp` has no counterpart in pipy. An
unknown `builtin:` name after `--extension`, `builtin:llama.cpp` included,
ends the startup as in Pi with `Error: Failed to load extension
"builtin:<name>": Unknown built-in extension: builtin:<name>`, a hint and
status 1; `--list-models` ignores it.

### Diagnose connection problems

- **See what is wrong.** [`pipy mcp list`](#list) connects to every enabled
  server and prints its state, its tools and its whole error; it exits with
  status 1 when an entry of `mcp.json` is invalid or an enabled server is
  not connected. In a session, [`/mcp`](#the-mcp-manager) shows the same
  error for a server, with the end of the stderr of a stdio server that
  failed. The [startup report](#startup-report) names every such server
  once.
- **An entry is not there.** An invalid entry is skipped and reported as
  `config error:`, see the [configuration rules](#configuration-rules). A
  project's `.pipy/mcp.json` is read only in a trusted project. After a
  change to a file, run [`/reload`](#reloading).
- **A stdio server fails to start.** `command` is one executable, not a
  shell line, and a value of `env` that cannot be resolved fails the
  connect with a message that names the key, see
  [values resolved at connect time](#values-resolved-at-connect-time).
- **An HTTP server fails.** pipy tries a connect three times after a
  network failure or a status 408, 429 or 5xx (not 501), see
  [HTTP servers](#http-servers). A server with an `Authorization` header
  that answers 401 has failed; check the header's value.
- **A server needs a sign-in.** Sign in with `/mcp login <server>` or
  `pipy mcp login <server>`, see
  [authenticate with OAuth](#authenticate-with-oauth). For a server whose
  discovery does not lead to its authorization server, or that does not
  let pipy register a client, see `authServerMetadataUrl`, `clientId` and
  `clientName` in the [OAuth settings](#oauth-settings).
- **A server was connected and is not any more.** It is `disconnected` and
  the next call connects it again, see [states](#states);
  `/mcp reconnect <server>` does so at once.
- **A request takes too long.** `timeout` is the time one request may
  take, 60 seconds by default.
- **An HTTP server stays `connecting`.** As in Pi, pipy waits for an HTTP
  server to accept a notification, `notifications/initialized` after the
  handshake included, with no deadline. A server that never accepts it stays
  `connecting` until the session ends. The `/mcp` subcommands first wait
  for the servers still connecting from the start of the session, and
  `/mcp reconnect` and `/mcp logout` then wait for a connect of their server
  as well. Escape ends either wait: a subcommand stopped in the first is not
  run, a logout stopped in the second has already deleted the credentials.
  `pipy mcp logout` deletes them without connecting.
- **The server connects and the model does not use its tools.** With the
  default exposure the tools are called from codemode scripts, which needs
  the [codemode runtime](codemode.md#installing); see
  [control tool exposure](#control-tool-exposure) for the warning pipy
  shows and for the other exposures.
- **What the server said.** The log messages a server sends are in
  `mcp.log`, see [server log](#server-log).

## The `pipy mcp` commands

```bash
pipy mcp add <server> [options] -- <command> [args...]
pipy mcp add <server> [options] --url <url>
pipy mcp remove <server> [-l]
pipy mcp list [--json]
pipy mcp login <server> [--timeout <seconds>]
pipy mcp logout <server>
```

The commands work without a session, in the current directory. They load no
extension and read no settings, so they see only the servers of the two
`mcp.json` files, and [turning MCP off](#turning-mcp-off) for sessions does
not turn them off. `pipy mcp`, `pipy mcp help` and `--help` or `-h` anywhere
after `mcp` print the usage text.

### Add and remove

`add` writes one entry and `remove` deletes one, in the user-level `mcp.json`
or, with `-l` or `--local`, in `.pipy/mcp.json` of the current directory. Both
keep the rest of the file and its indentation. `add` replaces an entry of the
same name, checks the entry with the
[configuration rules](#configuration-rules) first and writes nothing when it
is invalid. It does not connect to the server.

After the server name and the first word of the command, everything belongs
to the command, so the command's own options need no `--`:

```bash
pipy mcp add files node server.js --port 1
```

Options of `pipy mcp add` go before the command, or before `--`:

| Option | Applies to | Writes |
| --- | --- | --- |
| `--env KEY=VALUE` (repeatable) | stdio | `env` |
| `--cwd <dir>` | stdio | `cwd` |
| `--url <url>` | HTTP | `url`, in place of a command |
| `--header KEY=VALUE` (repeatable) | HTTP | `headers` |
| `--bearer-token-env-var <NAME>` | HTTP | the header `Authorization: Bearer ${NAME}` |
| `--oauth-client-id`, `--oauth-client-secret`, `--oauth-callback-port`, `--oauth-client-name` | HTTP | `oauth.clientId`, `oauth.clientSecret`, `oauth.callbackPort`, `oauth.clientName` |
| `--exposure <mode>` | both | `exposure` |
| `--description <text>` | both | `description` |

An option for the other kind of server is an error (`--env only applies to
stdio servers.`), as is a pair without `=` or without a key. A value is the
next argument, whatever it looks like.

`add` prints what it did and how to check it:

```text
Added global MCP server "files" in /home/me/.pipy/mcp.json.
Check it with: pipy mcp list
```

For a project server in a project that is not trusted it adds that the file
is ignored until you start pipy there and trust the project. For an HTTP
server without an `Authorization` header the last line also names
[`pipy mcp login <server>`](#log-in-and-out), for the case that the server
wants a sign-in.

`remove` fails when the file does not have the entry and says where the
server is defined instead: `It is defined in <path>; use --local.` or `...;
omit --local.`

### List

`pipy mcp list` connects to every enabled server, all at the same time, reads
its tools and closes the connection again. For each server it prints the
state, the exposure and the scope, then the command or URL, and after that
what applies: the project file that overrides it, its tools, the number of
its resources and URI templates, and the error.

```text
filesystem: connected, 2 tools (direct, global)
  npx -y @modelcontextprotocol/server-filesystem .
  tools: read_file, write_file [hidden]
  resources: 12, URI templates: 1
broken: failed (codemode, global)
  no-such-server
  [Errno 2] No such file or directory: 'no-such-server'
parked: disabled (codemode, project)
  node server.js
config error: /home/me/.pipy/mcp.json: server "bad" needs either "command" (stdio) or "url" (streamable HTTP)
```

A tool is followed by its exposure in brackets when `toolExposure` gives it
another one than the server's. The `resources:` line appears for a server
that declares the `resources` capability and counts what it lists, without
resources for MCP Apps (a `ui://` URI, or a MIME type with
`profile=mcp-app`). The exit status is 1 when an entry of a file
is invalid or an enabled server is not connected, else 0, so a script or an
agent can use the command to check an `mcp.json` it wrote. A server that
does not answer is given up after its `timeout` (60 seconds by default).

`--json` prints one object instead:

```json
{
  "servers": [
    {
      "name": "filesystem",
      "scope": "global",
      "source": "/home/me/.pipy/mcp.json",
      "enabled": true,
      "exposure": "direct",
      "transport": "npx -y @modelcontextprotocol/server-filesystem .",
      "state": "connected",
      "tools": [
        "read_file",
        "write_file"
      ],
      "toolExposure": {
        "write_file": "hidden"
      },
      "resources": 12,
      "resourceTemplates": 1
    }
  ],
  "errors": []
}
```

`override` (the project file that overrides the server), `toolExposure`,
`resources` with `resourceTemplates` (a server with the `resources`
capability) and `error` are present only when they apply; `note` is the line about an ignored
project file.

The project file is read only when a decision to trust the project is
already saved; the commands never ask, and the `defaultProjectTrust` setting
and `--approve` do not count. A project file that exists but is not read is
reported: `<path> is ignored because the project is not trusted. Start pipy
in the project to trust it.`

### Log in and out

`pipy mcp login <server>` signs in to a server that
[uses OAuth](#sign-in-with-oauth). It connects once to find out whether a
sign-in is needed:

- A server that connects needs none: `Already signed in to MCP server
  "<name>" (<n> tools).`
- A server that fails for another reason prints `MCP server "<name>" failed
  to connect: <error>` and status 1.
- Otherwise it prints `Sign in to MCP server "<name>" in your browser:` with
  the authorization URL on the next line, opens that URL in your browser and
  waits. When you approved, the browser is sent to a port on this machine,
  where pipy answers `Signed in to the MCP server. You may now close this
  page.` The command then connects with the new token and prints `Signed in
  to MCP server "<name>" (<n> tools).` When that connect fails it prints
  `Signed in, but <error>` and status 1; the credentials are stored anyway.

When the browser runs on another machine (over SSH, for example) it cannot
reach that port and shows an error page for an address that starts with
`http://127.0.0.1:`. In a terminal the command asks for that address: `If the
browser cannot reach this machine, paste the URL it was redirected to:`.
Paste the whole address from the browser's address bar. An empty line
cancels the sign-in. A pasted text is refused with a reason when it is not a
full URL, is not the address this sign-in redirects to, belongs to another
sign-in or carries no code. When standard input is no terminal, as when an
agent runs the command, only the browser can finish the sign-in.

`--timeout <seconds>` limits the whole sign-in, from the first request to
the authorization server to the stored token; the default is 300 and the
value must be a positive number. When the time is up, or you cancelled, the
command prints `Sign-in to MCP server "<name>" was cancelled or not completed
within <n> seconds.` and ends with status 1. Any other failure prints
`Sign-in to MCP server "<name>" failed: <error>`.

`pipy mcp logout <server>` deletes the stored credentials of the server and
prints `Signed out of MCP server "<name>".`, or `No stored credentials for
MCP server "<name>".` It does not tell the authorization server.

Both commands fail for a name that is in no file they read (`No MCP server
named "<name>". Configured: <names>.`, with the note about an ignored project
file when there is one) and for a server that does not use OAuth (`MCP server
"<name>" does not use OAuth. Only HTTP servers without an Authorization header
do.`).

A session that is running while you sign in, or while the agent runs the
command for you, notices it: when its next turn starts it connects the
server again, see [sign-in with OAuth](#sign-in-with-oauth).

### Differences from Pi

- `logout` reports a credentials file it cannot read as `Could not update
  <path>: <reason>` with status 1.
- `logout` waits for a token refresh that is running for the server, at
  most 25 s, so that a refresh that ends in that time cannot store the
  tokens again after the sign-out; Pi deletes them at once. A refresh that
  is still running after 25 s can, as in Pi.
- When the question for the redirect URL ends without an answer, pipy ends
  its line, so the next output starts on a new one.
- The usage text and the hint are plain text; Pi prints parts of them bold
  or dim.
- A trust store that cannot be read ends `list`, and `add` to a project file
  before it writes, with the store's error and status 1. Pi's `add` writes
  the entry first and then stops with that error.
- Error texts of the operating system and of the JSON parser are Python's.

## Authenticate with OAuth

A remote server that uses OAuth needs no credentials in `mcp.json`:

```json
{
  "mcpServers": {
    "issues": { "url": "https://issues.example.com/mcp" }
  }
}
```

When the server rejects a connection without a token, pipy lists it as
`needs sign-in`. Choose `Sign in` in [the `/mcp` manager](#the-mcp-manager),
run `/mcp login issues`, or run `pipy mcp login issues` in a shell. pipy
opens the authorization page in your browser and waits until you approved.
When the browser runs on another machine, over SSH for example, paste the
address the browser was redirected to. A running session uses the new
credentials from its next turn on.

pipy registers itself with the authorization server, stores the tokens in
`mcp-auth.json` in the config home and refreshes an access token when it
expires or the server rejects it. When a server later asks for more scope,
pipy asks you to sign in again. Signing out deletes the stored credentials.

Credentials belong to a server's name and URL. Two servers with one URL and
different names, one per account for example, sign in separately; a server
with the same name and URL in the user-level and a project `mcp.json` has
one sign-in.

OAuth applies to an HTTP server without an `Authorization` header and
without `auth`. The sections below describe what a connection does with
the stored credentials and what a sign-in does, the
[`oauth` settings](#oauth-settings) for servers that need more than the
defaults (a client you registered yourself, a fixed redirect address, a
scope, another client name, a Client ID Metadata Document, the address of
the authorization server's metadata), and [`auth`](#a-providers-token) for
a server that takes the token of a model provider.

### Sign-in with OAuth

An HTTP server signs in with OAuth unless its entry has an `Authorization`
header (in any letter case) or `auth`. You sign in with
[`/mcp login <server>`](#the-mcp-command) in a session or with
[`pipy mcp login <server>`](#log-in-and-out) in a shell. Both open a browser
and store the credentials in [the credentials file](#the-credentials-file).
As in Pi, the browser is opened with `open` on macOS, `rundll32` on
Windows and `xdg-open` elsewhere, and the sign-in does not wait for it: a
launcher that takes its time delays neither the prompt for the pasted
address nor the end of the sign-in by its time limit or by cancelling, and
it gets none of pipy's input or output.
Nothing else opens a browser; connections use what is stored:

- Requests to such a server carry the access token stored for it in
  `mcp-auth.json` in the config home, and none when nothing is stored. The
  configured headers are sent as usual.
- A token within 30 seconds of its expiry is refreshed before a request, and
  a token the server rejects with status 401 is refreshed and the request
  made once more. Several sessions and `pipy mcp list` runs that use one
  server at the same time refresh its token once.
- When that is not possible, the server is in the state `needs-auth`: when
  nothing is stored, when no refresh token is stored or the authorization
  server refuses it or does not answer within 15 seconds, when the server
  asks for more scope than was granted (status 403 with
  `insufficient_scope`), and when it answers 401 again after a refresh.
  The connect or the call fails with `MCP server "<name>" requires sign-in.
  Run /mcp to sign in.`, the [startup report](#startup-report) and `/mcp`
  list the server as `needs sign-in`, and `pipy mcp list` adds `sign in
  with: pipy mcp login <name>`. The next call to the server connects again
  and finds the credentials stored by then.
- A session notices a sign-in made outside it. For every server that needs
  a sign-in it remembers what was stored when the need arose, and at the
  start of each turn it compares that with the credentials file. A server
  whose stored tokens changed is connected again before the turn's request
  is built, so the turn has its tools. That is how `pipy mcp login <name>`
  works when the agent runs it through `bash`: the model's next turn can
  use the server. Escape while such a server connects cancels the run; the
  server goes on connecting.
- A server with an `Authorization` header that answers 401 is a failed
  server with the error `MCP server requires authentication`, as is any
  server without `auth` asked by code that was given no credential store.
  A server with `auth` never signs in with OAuth; see
  [a provider's token](#a-providers-token).

What a sign-in does:

- It listens on `127.0.0.1` for the browser: on `oauth.callbackPort` when
  that is set, else on the port the server's stored client was registered
  with, else on a free port. A port that is taken is replaced by a free one,
  unless it is the configured one; then the sign-in fails.
- A client that was registered for another redirect address than the one
  now in use is dropped together with its tokens, and a new one is
  registered under the name `pipy` (or `oauth.clientName`). A client
  configured with `oauth.clientId` is never dropped.
- A stored refresh token is tried first, so signing in again often needs no
  browser. It is not tried when the server asked for more scope.
- The scope asked for is `oauth.scope` together with the scope the server
  named when it rejected a request. After a rejection for too little scope
  (`insufficient_scope`) the scopes granted so far are asked for as well, so
  the new token can do what the old one could.
- An authorization response from another issuer than the server's
  authorization server is refused.
- Each request to the authorization server is limited to 15 seconds.

### OAuth settings

The `oauth` object of an HTTP server entry changes how pipy signs in. All
of it is optional; without it pipy registers itself with the server's
authorization server and listens on a free port.

```json
{
  "mcpServers": {
    "issues": {
      "url": "https://issues.example.com/mcp",
      "oauth": {
        "clientId": "pipy-desktop",
        "callbackPort": 8123,
        "scope": "issues:read issues:write"
      }
    }
  }
}
```

- `clientId` names a client you registered with the authorization server
  yourself, for a server that does not let clients register. pipy then
  never registers and stores no client. `clientSecret` is that client's
  secret, [resolved](#values-resolved-at-connect-time) each time a token
  is requested.
- `callbackPort` is the port the sign-in listens on. The redirect address
  is then `http://127.0.0.1:<port>/callback`, which is what you register
  with a client of your own.
- `callbackUrl` is the redirect address, for a client that was registered
  with another host name or path, for example
  `http://localhost:8123/oauth/done`. With a port it is sent to the
  authorization server exactly as you wrote it. Without one, the port pipy
  listens on is added: `callbackPort`, or a free port. `localhost` is
  served on `127.0.0.1`.
- `scope` lists the scopes to ask for, separated by spaces.
- `clientName` is the name pipy registers under, instead of `pipy`. It is
  sent only when a client is registered. A server you already signed in to
  keeps its registered client, so after changing the name run `pipy mcp
  logout <server>` and sign in again.
- `authServerMetadataUrl` is the address of the authorization server's
  metadata document, for a server whose own discovery does not lead to it.
  The document is used as it is: its `issuer` is not compared with what
  discovery would expect. Nothing about it is stored with the credentials,
  so a changed address needs no new sign-in.
- `clientRegistration` is `dcr` (the default: dynamic client registration)
  or `cimd`, see below.

With `"clientRegistration": "cimd"` pipy registers no client. It identifies
with a Client ID Metadata Document: its client ID is the `https` address of
a JSON document that describes the client, which the authorization server
fetches. pipy has no document of its own, so you host the documents and
name their directory in `clientMetadataBaseUrl`:

```json
"oauth": {
  "clientRegistration": "cimd",
  "clientMetadataBaseUrl": "https://id.example.com/oauth"
}
```

- The authorization server must say in its metadata that it accepts such
  documents (`client_id_metadata_document_supported`) from clients without
  a secret (`none` among `token_endpoint_auth_methods_supported`).
  Otherwise the sign-in fails with `The authorization server does not
  support Client ID Metadata Documents for public clients; remove
  oauth.clientRegistration "cimd"`, and no client is registered instead.
- For an authorization server that names itself in its responses
  (`authorization_response_iss_parameter_supported`), the client ID is
  `<base>/client.json` and the redirect address is
  `http://127.0.0.1:<port>/callback`.
- For any other, the client ID is `<base>/<id>/client.json` and the
  redirect address ends in `/callback/<id>`. `<id>` identifies the MCP
  server: 12 characters, the URL-safe base64 of the first 9 bytes of the
  SHA-256 of the server's URL without its fragment. The response is
  accepted only at that address, so one from another authorization server
  cannot be taken for it. The URL is hashed in the form pipy reads it in
  (host in lower case, no default port, `/` for an empty path), so compute
  the `<id>` with pipy's own function, using the Python pipy is installed
  in (`uv run python` in a checkout):

  ```sh
  python -c 'import sys; from pipy_harness.native.mcp.credentials import callback_id; print(callback_id(sys.argv[1]))' https://issues.example.com/mcp
  ```

- Each document has to list the redirect address its sign-ins use, with
  the port left to the authorization server's rules for loopback addresses
  or fixed with `callbackPort`. A `callbackUrl` set with `cimd` keeps the
  path `/callback`; it can change the host name to `localhost` and name the
  port.
- The document is not stored with the credentials. A client that was
  registered before you set `cimd` is dropped with its tokens at the next
  sign-in.

Differences from Pi: Pi identifies with documents on its own site and has
no `clientMetadataBaseUrl`. The `<id>` is computed over the URL as pipy's
URL parser reads it, which for a URL with unusual characters may not be the
text Pi's parser produces.

### A provider's token

Some MCP servers accept the token of a model provider you are logged in to.
For such a server, name the provider in the user-level `mcp.json`:

```json
{
  "mcpServers": {
    "radius": {
      "url": "https://mcp.radius.example/mcp",
      "auth": { "provider": "radius" }
    }
  }
}
```

- Every request to the server carries `Authorization: Bearer <token>` with
  the token the provider has at that moment. pipy asks for it before each
  request and keeps no copy, so a login, a logout or a refreshed token
  applies to the next request. Nothing is written to `mcp-auth.json`.
- The token is the provider's key from the sources a model request reads
  ([credentials and auth sources](providers.md#credentials-and-auth-sources)),
  in Pi's order:
    - The key given with `--api-key`, for the provider of the model the
      session starts with only, as in Pi. A server whose `auth.provider`
      names another provider is never sent this key; it gets that
      provider's own token from the sources below, or none. For its own
      provider the key replaces every source below, also for a provider
      an extension registered. A provider that signs in with OAuth only
      then has no token, as in Pi: `openai-codex` unless `models.json`
      configures an `apiKey` for it, and an extension provider with
      `oauth` unless `models.json` configures an `apiKey` for it or it
      replaces a built-in provider other than `openai-codex`.
    - For `openai-codex`, the Codex login of `/login openai-codex` or
      `pipy auth openai-codex login`, which is kept in its own file. It is
      refreshed first when it is about to expire, as before a model
      request. Without a login the sources below are asked, as for a
      `models.json` model of that provider with another `api`; a login
      that cannot be read or refreshed is no token. Where such a model
      uses a stored key while there is a Codex login, the server is still
      sent the login: the token is the provider's, not a model's.
    - What is stored for the provider in the auth store, `auth.json`, where
      `/login <provider>` puts a login: an API key entry (the name of a set
      environment variable is that variable's value, `!command` is the
      output of the command, which runs once and whose first result is
      kept until pipy exits, as in Pi), or a stored OAuth login. A login
      is refreshed first when it expires within five minutes, as Pi
      refreshes every login before a request:
      `github-copilot` and `openai` as before a model request, any other
      built-in login (`anthropic`, for example) under the lock of
      `auth.json`, where the refreshed login is saved. A login that cannot
      be refreshed is no token. A stored entry that has no token, such as
      an OAuth login without an access token or the login of a provider
      that has no OAuth sign-in, is no token: the sources below are not
      asked.
    - The provider's API-key environment variable.
    - The `apiKey` that `models.json` configures for the provider, resolved
      like a stored key, except that a `!command` runs for every request,
      as in Pi.

    A provider that an extension registered is answered from `--api-key`
    as above, else from `auth.json` and its API-key environment variable
    only, since model requests leave its credentials to the extension.
    Its stored login is refreshed through the extension's
    `oauth.refresh_token` when it expires within five minutes and saved,
    and the token is the extension's `oauth.get_api_key` of it, as in Pi;
    these callbacks then run on the thread that sends the MCP request. The
    login of an extension provider without `oauth` is no token. A provider
    without any of these has no token, and the request carries none. The same holds when `auth.json` exists and cannot be read: no
    later source is used in its place.
- The server never signs in with OAuth: `/mcp login` and `pipy mcp login`
  answer that it does not use OAuth, and a 401 is not answered with a
  refresh.
- When the server answers 401, it is in the state `needs-auth`, and the
  connect or the call fails with `MCP server "<name>" requires sign-in. Run
  /login <provider> to sign in.` The startup report and `/mcp` list it as
  `needs sign-in`. After `/login <provider>`, the next call to the server
  connects it again; `/mcp reconnect <name>` does so at once.
- `auth` is refused in a project file, and needs an `https` URL or a
  loopback host, so a project cannot send your token anywhere
  ([configuration rules](#configuration-rules)).

Differences from Pi:

- Ambient cloud credentials (an AWS profile, Google application default
  credentials) are no token for an MCP server.
- `pipy mcp list` knows no provider logins, as `pi mcp list` does not: it
  sends such a server no token, reports `needs sign-in` when the server
  wants one, and then prints `sign in with: pipy mcp login <name>`, which
  does not apply to this server. Log in to the provider in a session.

## Control tool exposure

| Exposure | Behaviour |
| --- | --- |
| `codemode` (default) | Not declared to the model. [Codemode](codemode.md) scripts call the tools (`tools.mcp__filesystem__read_file(path="a")`) and find them with `search_tools()`. |
| `deferred` | Not declared until [`tool_search`](#tool-search) loads a match; the model then calls the tool directly. |
| `direct` | Declared to the model like a built-in tool, and callable from scripts. The first prompt waits for the server, so its first request declares the tools; a server that connects later adds them to the next model request. |
| `hidden` | Registered, and cannot be called. |

`toolExposure` sets the exposure of single tools. Its keys are tool names
as the server has them, or patterns in which `*` matches any characters;
an exact name wins over a pattern, and of several patterns the first that
matches (see [configuration rules](#configuration-rules)). Here the
server's tools are loaded by `tool_search`, except one that is declared to
the model, some that are left to scripts and some that cannot be called:

```json
{
  "mcpServers": {
    "github": {
      "url": "https://api.githubcopilot.com/mcp/",
      "exposure": "deferred",
      "toolExposure": {
        "search_code": "direct",
        "get_*": "codemode",
        "delete_*": "hidden"
      }
    }
  }
}
```

A tool that no key matches has the server's exposure, here `deferred`. To
offer only chosen tools of a server, give the server `"exposure": "hidden"`
and name those tools in `toolExposure`.

[`pipy mcp list`](#list) marks the tools whose exposure differs from their
server's, and so does `Tools` in [the `/mcp` manager](#the-mcp-manager).
In the terminal, the manager also changes a server's exposure and enables
or disables a server while the session runs, and saves the change to
`mcp.json`.

pipy turns on the tool that reaches the undeclared tools. When an enabled
server has a tool with `codemode` exposure it activates `codemode`, and when
one has a tool with `deferred` exposure it activates `tool_search`. It decides
this from the configuration when the session starts, before any server
connects, so the first model request already declares the tool. Set
`"autoEnableCodemode": false` at the top level of `mcp.json` to keep
`codemode` off.

Either tool reaches both exposures: scripts can call `deferred` tools, and
`tool_search` can load `codemode` tools. So with `autoEnableCodemode` false
you can still reach the tools by enabling `tool_search` yourself
(`"defaultTools": ["+tool_search"]`). To have `codemode` without any MCP
server, add `"defaultTools": ["+codemode"]` to the
[settings](settings.md).

When such tools exist and neither tool is active, pipy warns once in a
session:

```text
MCP tools are only reachable from the codemode or tool_search tool, but neither is active; they cannot be called.
```

With ` (autoEnableCodemode is false)` after `active` when that setting is the
cause. Other causes: `--tools`, `--exclude-tools` or `--no-tools` removed
both tools, or codemode's runtime is not installed. Codemode needs an
[installed runtime](codemode.md#installing); without it pipy also prints
`pipy: codemode unavailable: <reason>`, and the tools of a server with the
default exposure cannot be called until you install the runtime or choose
another exposure.

`--tools` and `--exclude-tools` apply to MCP tools as described under
[MCP tools](usage.md#mcp-tools).

The model is not given the tools of `codemode` and `deferred` servers, so it
is told which servers there are, see
[the servers in the system prompt](#the-servers-in-the-system-prompt).

Different from Pi:

- Pi always has `codemode` registered. pipy registers its built-in `codemode`
  when something asks for it, because registering it tests the runtime with a
  short self-test. A server with `codemode` exposure asks for it when the
  session starts, so such a session starts a little later than one without;
  an extension's `ctx.set_active_tools(...)` that names `codemode` asks for
  it too. Until then `ctx.get_all_tools()` does not list it.
- With `autoEnableCodemode` false pipy does not test the runtime. The warning
  then names that setting whenever the tool filters would keep `codemode`,
  also when the runtime is not installed.

### The servers in the system prompt

Every enabled server that has `codemode` or `deferred` tools is listed in the
`mcp_servers` section of the system prompt, sorted by name:

```text
<mcp_servers>
MCP servers whose tools are not declared to you. Call the tools of `codemode` servers from codemode scripts. Load the tools of `tool_search` servers with `tool_search`.
- mcp__docs (codemode): Search the product docs
- mcp__tracker (tool_search): Issues and pull requests of the tracker.
</mcp_servers>
```

- The first line explains only the ways the listed servers use.
- A server is listed as `codemode` when its `exposure`, or any `toolExposure`
  value, is `codemode`, and as `tool_search` otherwise. This is read from the
  configuration, so a server is listed before it has connected. A server
  that has only `direct` tools is not listed, because the model is given
  its tools themselves. A server that has only `hidden` tools is not listed
  either: its tools cannot be called. Without a listed server there is no
  section.
- The text after the colon is the first line of the server's `description`
  in `mcp.json`. Without one it is the first line of the instructions the
  server sent when it connected, so it is missing until then. It is cut to
  250 characters, ending in `…`.
- The section is at most 4096 characters long. With many servers the
  summaries are cut to the same shorter length. When even the names do not
  fit, the last servers are left out and the section ends with
  `- … <N> more servers; find their tools with search_tools()`.

pipy writes the section when a prompt starts, after the
[first prompt's wait](#waiting-for-servers) for servers with `direct` tools.
When it differs from the section the conversation already has, for example
because a server connected and its summary is now known, the new section is
appended to the conversation as a change of the system prompt. The earlier
messages and the tool declarations stay as they are, so a provider's prompt
cache keeps them. The rest of a server's instructions is never put into the
prompt; a script reads them with `describe_namespace("mcp__docs")`.

An extension can read, change or remove the section before a run, see
[prompt sections](extension-api.md#prompt-sections).

Different from Pi: the closing line names `search_tools()`, the name of the
function in pipy's Python scripts (`searchTools()` in Pi). A summary is never
cut in the middle of a character; Pi can cut one outside the Basic
Multilingual Plane in half.

### Waiting for servers

Servers connect while you type, so their tools are usually there when they
are needed. Where they might not be, pipy waits:

- **The first prompt** of a session, and the first one after a `/reload`,
  waits for the servers that have `direct`
  tools (the server's `exposure`, or any `toolExposure` value, is `direct`)
  and are still connecting, so that the first model request declares those
  tools. It waits at most 10 seconds. After that the prompt is sent and pipy
  shows `MCP servers are still connecting; their tools become available once
  connected.`; the tools follow with the request after the server connected.
  Later prompts do not wait. Servers without `direct` tools never hold a
  prompt.
- **A codemode script** waits for the servers it names before it starts.
  pipy reads the script's source: `tools.mcp__docs__search(...)` and a name
  built as `"mcp__docs__" + kind` both wait for the server `docs` (a `-` in
  a server's name is a `_` in the script), as do other spellings such as
  `tools.mcp.docs.search`. A script that uses `api(...)`,
  `search_tools`, `describe_namespace`, `describe_tool` or `ALL_TOOLS`, or
  `tools.mcp` on its own, waits
  for every enabled server, since it may call whatever it finds. A script
  that names no server waits for none.
- **`tool_search`** waits for every enabled server, so it searches all their
  tools.
- **The [resource tools](#use-resources)** wait for every enabled server, so
  a listing covers all of them.
- **A call to an MCP tool** waits for its own server while a new connection
  attempt for it is under way, for example after `/mcp reconnect`.

A wait for a tool call has no time limit of its own. It ends when the server
connected or its connection failed (the call then runs and reports what it
finds), and when you cancel the turn: Escape in the terminal, or an abort in
the JSON and RPC modes, ends the wait and cancels the call like a running
tool. Escape during the first prompt's wait only ends the wait: the prompt
is sent without waiting further.

An extension tool that reaches other tools gets the same wait by declaring
`reaches_tools`, see the
[extension API](extension-api.md#extension-tool-metadata).

Different from Pi:

- In Pi the first prompt's wait cannot be interrupted; it always runs to its
  10 seconds or to the server's answer.
- An embedding program sets the 10 seconds with
  `McpOptions(startup_wait_seconds=...)` (Pi `startupWaitMs`, in
  milliseconds), see [MCP in an embedded session](#mcp-in-an-embedded-session).
  There is no setting for it.
- A `reaches_tools` function that raises fails the call in Pi. In pipy the
  call waits for every server and then runs, as if the function had returned
  `"all"`; the same holds for a return value that is neither `"all"` nor a
  list of words.

### When tools change

A server can announce a new tool list while it runs. New tools are
registered, and a tool the server no longer offers is removed: the model is
not given it any more and a call to it is an unknown tool. A tool that comes
back is available again with its configured exposure. As in Pi,
`ctx.get_all_tools()` still lists a removed tool, and the tools of a server
you disabled, with exposure `hidden` (see
[listing tools](extension-api.md#extension-tool-metadata)); `/mcp` does not count
them. `/reload` starts the servers again and the list with them.

A server's tools keep the order they were registered in, as Pi keeps the
place of a tool it registers again: a new list that orders them another
way, or drops a tool and offers it again later, leaves them where they
were, and a new tool comes after the server's others. So of two tools that
match a [`tool_search`](#tool-search) query equally well, the same one
comes first before and after the change. The servers follow each other in
the order of the configuration; in Pi it is the order in which they
connected.

A call that was already on its way fails with one of these messages:

| Message | When |
| --- | --- |
| `MCP tool "<server>/<tool>" is no longer available.` | The server withdrew the tool, or its exposure is `hidden`. |
| `MCP server "<server>" is disabled.` | The server is disabled, or the session has ended. |
| `MCP server "<server>" is still starting.` | The server has no connection yet. |

When a server process exits, its tools stay registered and the next call
starts it again.

## Tool search

`tool_search` is a built-in tool that finds tools the model has not been
given and loads them. It is off by default; enable it with
`"defaultTools": ["+tool_search"]` or `--tools +tool_search`. An extension
can activate it with `ctx.set_active_tools(...)`.

A tool with exposure `codemode` or `deferred` is registered without being
declared to the model. MCP tools have `codemode` exposure by default, and
an extension tool can declare either, see
[tool metadata](extension-api.md#extension-tool-metadata). `tool_search` takes a `query` and an optional `limit` (default 8),
ranks the registered `codemode` and `deferred` tools that are not declared
yet, and activates the best matches. The next model request declares them,
and the model calls them like any other tool. It uses the same ranking as
[`search_tools()`](codemode.md#globals) in codemode scripts: the query
is matched against a tool's name, its description, the descriptions and
property names of its input schema, and its namespace.

The result names what was loaded, one line per tool with the first line of
its description:

```text
Loaded 2 tools. They are available from your next call:
- docs_search: Search the docs.
- docs_fetch: Fetch one page of the docs.
```

When nothing matches, or every matching tool is already declared, the result
is `No matching tools found.` An empty query fails with `query must not be
empty`, and a limit that is not a positive integer fails with `limit must be
a positive integer`.

Loaded tools are recorded in the session like other tool changes, so they
stay declared on that branch: `/tree` to an entry before the load drops the
tool, and `/tree` to a later entry declares it again. After a `/reload` a
loaded MCP tool is declared again once its server has connected, see
[Reloading](#reloading); a loaded extension tool is declared again when
the reloaded extensions register it before the next prompt starts (also in
a `before_agent_start` handler), also with `--tools` or `--exclude-tools`
given, as in Pi. A tool whose server is disabled, or that its server
stops offering, is no longer declared; when it comes back, a `direct` tool is
declared again, and a tool `tool_search` had loaded has to be loaded again,
as in Pi. A session that is resumed in a new pipy process starts from the
configured tools, as in Pi's CLI.

`tool_search` never loads `direct`, `model-only` or `hidden` tools, and it
does not load a tool that `--tools` or `--exclude-tools` filters out. With
`--tools read,tool_search` it can still load the MCP tools the list does not
name, because a list of plain names keeps them registered (see
[MCP tools](usage.md#mcp-tools)). Scripts
cannot call it; they use `search_tools()` and call the tool they found. Its
description is fixed text that names no tool, so it does not change when
tools register.

Differences from Pi:

- When the listing would be longer than 64 KiB, the lines that do not fit
  are replaced by `(and <n> more)` (a bound of `tool_search` itself; a tool
  result has no length cap since DE45g-F6). Every matched tool is
  loaded all the same.
- `limit` is declared as a JSON number, as in Pi. `"3"` is converted to `3`
  before validation, as Pi converts it; a value no conversion fits
  (`"three"`) is refused.
- `tool_search` is registered with pipy's own built-in tools. A session made
  with the [Python SDK](sdk.md#codemode-tool-search-and-mcp) has it only when
  it is created with `tool_search=True`.

## Use resources

When a connected server offers
[resources](https://modelcontextprotocol.io/specification/2025-11-25/server/resources),
pipy adds the three resource tools that Codex and OpenCode use:

- `list_mcp_resources` lists resources as JSON: `{server?, resources:
  [{server, uri, name, ...}], nextCursor?}`. With `server` it lists one page
  of that server, and `cursor` (the `nextCursor` of the answer before)
  continues with the next page. Without `server` it lists every page of
  every server, the servers in name order; a server that could not be listed
  is named under `errors` (`[{server, error}]`) and the others are still
  listed. `cursor` without `server` fails with `cursor can only be used when
  a server is specified`.
- `list_mcp_resource_templates` lists URI templates the same way, under
  `resourceTemplates`. A server that does not implement the method has none.
- `read_mcp_resource` reads a resource by `server` and `uri`. Text reaches
  the model as text. Binary content of a text type is decoded; other binary
  content is saved to a file in the temp directory and the model gets the
  path, as for [tool results](#what-the-model-sees). When a read returns
  several contents (a directory, for example) each is preceded by a line
  `<uri>:`. A read without content gives `Resource <uri> is empty.`

The model receives a listing as one line of JSON. Listings and read text are
cut in the middle above 20 KB like [tool results](#what-the-model-sees),
with the full text in a file. A codemode script gets the object instead and
never a shortened one: the listing as above, and `{server, uri, contents}`
from a read, where `contents` are the server's entries (`uri`, `mimeType`,
and `text` or `blob`) without `_meta`.

```python
listed = tools.list_mcp_resources(server="docs")
page = tools.read_mcp_resource(server="docs", uri=listed["resources"][0]["uri"])
text(page["contents"][0]["text"])
```

Each listed item is what the server sent, without `_meta` and `icons`, plus a
`server` field. Resources for MCP Apps (a `ui://` URI, or a MIME type with
`profile=mcp-app`) are left out, because pipy does not render them.

The tools reach every enabled server that declared the `resources`
capability and whose `exposure` is not `hidden`. A name that is none of
these fails with `MCP server "<name>" has no resources. Servers with
resources: <names>`. A server counts from its first connect on, also while
it is disconnected: a listing or a read starts it again. The tools appear
when the first such server has connected. Their exposure is the widest among
those servers: `direct` if one of them is `direct`, else `codemode`, else
`deferred`; a `toolExposure` entry does not count. When they stop being
`direct` they are no longer declared to the model. When no such server is
left (disabled, or set to `hidden`) the tools stay registered but can no
longer be called. They are marked read-only (`read_only_hint`), and a
`tool_call` or `tool_result` handler sees their calls like any other.

For [`--tools` and `--exclude-tools`](usage.md#mcp-tools) the three tools
count as MCP tools, but their names do not start with `mcp__`: a pattern
`mcp__*` does not match them, so name them to declare or to exclude them.

A resource link in a tool result names the tool that reads it, when the
link's server is one the resource tools reach: `[Resource <uri> "<title>".
Read it with read_mcp_resource (server "<server>")]`.

pipy lists a server's resources and templates when it connects and again
when the server sends `notifications/resources/list_changed`, only to count
them: `pipy mcp list` shows `resources: <n>, URI templates: <m>`, and the
state of a connected server in the `/mcp reconnect` completion reads
`connected · 2 tools · 3 resources`. A server whose listing fails still
connects, with a count of 0.

An image resource (a `blob` with an `image/` type) reaches the model as an
image; see [images](#images-in-results). A script gets the `blob`.

Different from Pi:

- A number in a listed item is printed as Python prints it (`2048.0` stays
  `2048.0`).
- An HTTP server's resource request that failed with a transient status is
  [made once more](#http-servers) after 250 ms, as in Pi, but a call that is
  cancelled meanwhile ends at once.

## Permissions

A call to an MCP tool, from the model or from a script, runs through the same
tool pipeline as a call to a built-in tool. An extension's `tool_call`
handler can block it and a `tool_result` handler can change its result.
`ctx.get_all_tools()` reports each MCP tool with its exposure, its namespace
and the hints its server declares (`read_only_hint`, `destructive_hint`,
`idempotent_hint`, `open_world_hint`), so a permission extension can decide
by them. The hints are what the server says about itself; pipy does not
check them. A stdio server runs with your permissions, like `bash`.

A handler is given the tool's name, the call's id and its validated
arguments, which it may change (see
[call hooks](extension-api.md#extension-tool-metadata)). For a call that a codemode script
made, the handler's event carries the id of the `codemode` call as
`parent_tool_call_id`, and the [JSON](json.md) and [RPC](rpc.md) events
carry it as `parentToolCallId`.

## Extensions and SDK

An extension can add servers to a session, replace the built-in MCP support
or the tools that reach MCP tools, and a program that embeds pipy chooses
whether its sessions have MCP at all.

### Servers from extensions

An extension can add servers for the session with
`api.register_mcp_server(name, config)`, where `config` has the shape of an
`mcpServers` entry; see [MCP servers](extension-api.md#mcp-servers) in the
extension API. A registered server connects like a configured one: with the
session when the extension registered it while loading, at once when it
registers it later. `api.unregister_mcp_server(name)` closes it.

- Registered servers come after the configured ones in `/mcp` and in the
  [`mcp_servers` section](#the-servers-in-the-system-prompt), and have
  `extension` as their source in the manager. The server's screen names the
  extension.
- Enabling, disabling and changing the exposure of a registered server
  apply to the session and are saved nowhere.
- A server in `mcp.json` with the same name takes precedence, also when the
  names differ only in `-` and `_`. The registered server does not connect,
  and `/mcp` says so, in the manager above the list and in the printed
  status after the servers:

  ```text
  my-docs: connected, 2 tools (direct)
  overridden: "my_docs" registered by .pipy/extensions/docs.py is overridden by "my-docs" in /home/me/.pipy/mcp.json
  ```

- Nothing is saved. `/reload` loads the extensions again and the servers
  are those they register then.
- The [`pipy mcp` commands](#the-pipy-mcp-commands) load no extensions and
  see only the configured servers.
- With MCP [turned off](#turning-mcp-off) registered servers do not connect.
  Unless an extension handles the `mcp_servers_change` event, and so
  connects them itself, each one is reported once: `Extension "<path>"
  error: MCP server "<name>" is registered, but no loaded extension connects
  MCP servers; ...`.

### Replace the built-in MCP support

An extension that registers the `/mcp` command replaces the built-in MCP
support for sessions, as an MCP extension written for Pi does. pipy then
loads the session as with MCP [turned off](#turning-mcp-off): it does not
read `mcp.json`, connects no server, turns on neither `codemode` nor
`tool_search` for servers, and `/mcp` belongs to the extension. It says so
when the session starts and after a `/reload`:

```text
Extension my_mcp registers command `/mcp`, so built-in extension `mcp` was not loaded. To use `mcp`, run `pipy config list` and make sure it is enabled under built-in, then disable or remove the existing extension. We recommend only having one or the other loaded at a time.
```

Remove the extension, or turn it off, to get the built-in behaviour back;
`/reload` decides again, so this works in a running session. With MCP
turned off anyway (`--no-mcp`, `-builtin:mcp`) there is nothing to replace
and no notice.

Servers that extensions register with `api.register_mcp_server` are then
for the replacing extension: it receives them with the
`mcp_servers_change` event and `api.get_mcp_servers()`. If no extension
handles that event, each registration is reported once as described under
[servers from extensions](#servers-from-extensions).

An extension that registers a tool named `codemode` or `tool_search`
replaces the built-in tool of that name in the same way; see
[replacing built-in tools](extension-api.md#replacing-built-in-tools). pipy
activates the replacement for MCP servers, and waits for the servers its
calls need, only when the tool declares `reaches_tools`.

The [`pipy mcp` commands](#the-pipy-mcp-commands) load no extensions and
always use the built-in implementation.

Different from Pi:

- Only an extension's `/mcp` command replaces MCP. A prompt template or
  custom command named `mcp` takes the place of the command (see
  [the `/mcp` command](#the-mcp-command)) while the servers keep running.
- The notice names the extension by its name, where Pi shows its path, and
  points to `pipy config list`.
- pipy shows no notice when an extension replaces `codemode` or
  `tool_search`. In both, they are built-in extensions that are loaded
  unless they are replaced or turned off; in pipy the built-in `codemode` is
  registered only when something asks for it.
- A `/reload` reads `mcp.json` once before it knows the extensions it will
  load. When the reload brings an extension with `/mcp`, what was read is
  dropped: nothing connects and nothing is reported.

### MCP in an embedded session

A session made with the [Python SDK](sdk.md) has no MCP, no `codemode` and
no `tool_search` unless the program that creates it asks:

```python
from pipy_harness.sdk import CodemodeOptions, McpOptions, create_product_session

session = create_product_session(
    workspace=workspace,
    provider=provider,
    codemode=CodemodeOptions(),
    tool_search=True,
    mcp=McpOptions(),
)
```

`McpOptions()` is MCP as this page describes it: `mcp.json` from the config
home and the trusted project, the same transports, `mcp-auth.json` and
`mcp.log`. Its fields replace the configuration loader, the transport
factory, the credential store, the log path, the function that opens a
sign-in URL, the function that saves a change to a server, and the time the
first prompt waits. `-builtin:mcp` in the settings does not turn MCP off for
such a session; `RuntimeResourceOptions(no_mcp=True)` does. A server with
[`auth.provider`](#a-providers-token) is sent the provider's token from
`auth.json`, the environment, `models.json` and the Codex login, as in a
`pipy` session without `--api-key`.
[Codemode, tool search and MCP](sdk.md#codemode-tool-search-and-mcp) in the
SDK page has the fields, what activates the two tools, the differences from
Pi and a runnable example.

## Server connections

What pipy does with a configured server. An entry with a `command` is a
server process (stdio); an entry with a `url` is a server reached over
streamable HTTP, see [HTTP servers](#http-servers). Signing in to an HTTP
server is described under
[authenticate with OAuth](#authenticate-with-oauth).

### When pipy ends

A session closes its connections when it ends: `/exit`, Ctrl+D, the end of a
print or JSON run, the end of input in RPC mode. A server process gets the
close sequence of the [stdio transport](#what-exists-as-a-library): its stdin
is closed, its process group is sent SIGTERM after 500 ms and SIGKILL after a
further 2 seconds. The close is over when the server exited and its stdout
and stderr closed, so a child in the server's process group that keeps them
open and ignores SIGTERM is killed too, as with Pi. A child that started a
process group of its own is not signalled; pipy stops waiting for it after
the SIGKILL, where Pi waits until it ends. `pipy mcp list` does the same with
the servers it started.

SIGTERM and SIGHUP end pipy the same way, in every mode and for the `pipy
mcp` commands: the command is unwound as for any other exit, so the terminal
is restored and the servers are closed, and pipy exits with status 143
(SIGTERM) or 129 (SIGHUP). A second signal during that shutdown is ignored.
A shutdown that takes longer than 10 seconds, because the code of a tool or an
extension blocks, is cut short: the terminal is restored and pipy exits with
the same status, but, as after SIGKILL, closes no server.
A signal that is ignored when pipy starts (`nohup`) stays ignored. In RPC
mode the run in flight and running `bash` commands are aborted and queued
messages are not run, where the end of input lets them finish.

If pipy still ends without having closed a server, for example because the
signal arrived while a finished run was closing its servers, an exit hook
ends the servers that are left: their process groups are sent SIGTERM, and
SIGKILL when a server's close time (2 seconds) is over, and pipy exits when
they are gone. What is left of a server's group after the server exited,
such as a child that ignores SIGTERM, is sent SIGKILL.

Both the close and the exit hook reach a server's group after the server
exited only while pipy keeps the exited server unreaped, so its process id
cannot belong to an unrelated process yet. pipy waits for the exit with
`os.waitid`, or with a kqueue where Python has no `os.waitid` (macOS before
Python 3.13), and both leave the server unreaped. When SIGCHLD is ignored so
the system reaps the server itself, the group is not signalled once the
server is gone, so a child that outlives the server is not ended by pipy.

Nothing can be done when pipy is killed with SIGKILL. A server then ends
when it notices that its stdin closed, as a server should; one that does
not stays until it is killed.

Different from Pi: Pi exits with status 0 when its interactive mode is ended
by SIGTERM or SIGHUP; pipy uses 143 and 129 in every mode. Pi's exit hook
sends SIGTERM only and does not wait. An embedded
session ([MCP in an embedded session](#mcp-in-an-embedded-session)) installs
no signal handlers, as in Pi; the program that embeds it closes the session.

### Values resolved at connect time

- `timeout` is the time a request to the server may take, 60 seconds when not
  set. A progress notification for a request starts its time again.
- Each `env` value of a stdio server and each `headers` value of an HTTP
  server may refer to environment variables with `${NAME}` or
  `$NAME`; `$$` is a literal `$` and `$!` a literal `!`. A value that starts
  with `!` is a shell command, and its standard output, trimmed as
  JavaScript's `trim()` trims (a byte order mark too), is the value.
  The command runs on every connect, with a limit of 10 seconds. A variable
  that is unset or empty, or a command that fails or prints nothing, fails
  the connect with a message naming the server and the key or the header,
  for example `Failed to resolve MCP server "docs" env "API_KEY" from
  environment variable: DOCS_TOKEN` or `Failed to resolve MCP server "docs"
  header "Authorization" from environment variable: DOCS_TOKEN`. The server
  process gets pipy's environment plus the resolved `env`.
- A leading `~` or `~/` in `command`, in each of `args` and in `cwd` is the
  home directory. `--root=~/x` is passed as written.
- A relative `cwd` is relative to the session directory, and the session
  directory is the default.

`oauth.clientSecret` follows the same rules. It is resolved when a token is
refreshed, not when the server connects, so a secret that cannot be resolved
fails only the request that needed the refresh, with `Failed to resolve MCP
server "<name>" oauth.clientSecret from ...`.

### HTTP servers

A server with a `url` is reached over
[streamable HTTP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports#streamable-http).
Every request carries the configured `headers`. A server without an
`Authorization` header is also sent the OAuth token stored for it, see
[sign-in with OAuth](#sign-in-with-oauth), or with `auth` the token of a
provider, see [a provider's token](#a-providers-token).

- A connect that fails because the server cannot be reached, or because it
  answers with status 408, 429 or 5xx other than 501, is made again after
  250 ms and, if that fails too, once more after one second. The server
  stays `connecting` meanwhile and is `failed` with the last error after the
  third attempt. Any other failure is final at once.
- A resource read or listing the server answers with one of these statuses is
  made once more after 250 ms. A tool call is not repeated for that reason,
  because the server may have run it; the call fails with the status, for
  example `MCP HTTP request failed with status 502`.
- When the server no longer knows pipy's session, typically because it
  restarted, it answers a request with status 404. The server did not run
  that request, so pipy connects again, which starts a new session and lists
  the tools again, and makes the request once more. This holds for tool
  calls too. Requests that were in flight on the old session get the same
  answer and move to the new session the same way. A request that finds the
  new session expired as well fails with `MCP session expired`.
- No request is made more than twice.
- A redirect is followed, also to another host. The token and a configured
  `Authorization`, `Proxy-Authorization`, `Cookie` or `Host` header are not
  sent to the other host; every other configured header is. A redirect that
  cannot be followed (to an address that is not `http` or `https`, or more
  than 20 in a row) counts as a failure to reach the server.
- Closing a server, or ending the session, ends the wait before another
  attempt and, when the server gave the session an id, tells it that the
  session is over (a `DELETE`, given one second).
- A request that is cancelled or times out is given up as in Pi: the server
  is sent `notifications/cancelled`, and pipy goes on reading the event
  stream that answers the request, and resuming it, until the stream ends.
  What the server still sends there, such as a log message or a change of
  its tools, arrives; the late answer is dropped. Closing the server ends
  the stream.
- The event stream on which the server sends messages of its own is opened
  again when it drops, after the delay the server asks for or after one
  second, doubling up to 30 seconds. After five failures in a row pipy stops
  trying. A stream that delivered an event, or stayed open longer than the
  longest delay, ends the count, unless it ended before the length the
  server announced for it: such a cut-short stream is a failure.

Different from Pi:

- What counts as "cannot be reached" is any network failure Python reports
  (refused or reset connections, name lookup, TLS, a response that is not
  HTTP). Pi retries what `fetch` reports as a `TypeError`.
- Once the last request on a session the server forgot has ended, pipy
  closes that session's connection. Pi leaves it open.
- The wait before a resource request is made again ends when the call is
  cancelled or the server is closed. Pi waits the 250 ms out.

### States

A server is `connecting`, `connected`, `disconnected`, `needs-auth`,
`failed` or `closed`. `needs-auth` is described under
[sign-in with OAuth](#sign-in-with-oauth) and
[a provider's token](#a-providers-token).

- The first call connects. Calls that arrive while a connect is in progress
  wait for that one attempt. A stdio connect is not retried; an
  [HTTP connect](#http-servers) is, after some failures.
- The tools are listed only when the server declares the `tools` capability.
  When the server sends `notifications/tools/list_changed` they are listed
  again; if that fails, the error is `Failed to refresh tools: <reason>` and
  the earlier tools stay. Each notification starts a listing of its own, as
  in Pi, so a listing the server does not answer holds up none that follows.
  When several listings run, the one that ends last is kept, also when it was
  asked for first. The notifications that arrive while the server connects
  start one listing once it is connected.
- The resources and URI templates are listed, next to the tools, only when
  the server declares the `resources` capability, and again when it sends
  `notifications/resources/list_changed`, once per notification as for the
  tools. A change of the tools and a change of the resources are read
  independently, so a slow listing of one does not hold up the other. The resources are only counted: by
  `pipy mcp list`, and in the state of a connected server that the
  `/mcp reconnect` completion shows (`connected · 2 tools · 3 resources`). A
  listing that fails counts as empty and is no error of the server. What is
  known of a server's resources is kept while it is disconnected. The
  [resource tools](#use-resources) ask the server again at every call.
- The server's `instructions` are kept with surrounding whitespace removed.
- A connect that fails leaves the server `failed` with the reason, followed
  by the last 2000 characters of the server's stderr, and the call fails with
  `MCP server "<name>" failed to connect: <reason>`. The next call tries
  again.
- When the server exits or the connection drops, the server is
  `disconnected` with the error `Connection closed` and the end of its
  stderr. The next call starts it again. A child process that keeps the
  output of an exited server open does not delay this by more than a second
  and the close timeout: it is sent SIGTERM and then SIGKILL, as when the
  server is closed (Pi waits for it, and its calls run into their timeouts).
  An HTTP server has no connection
  that stays open, so it is never `disconnected`: a server that went away
  shows in the next request.
- Closing a server stops a connect in progress and returns when the server
  process is gone, or the HTTP session ended. Calls then fail with `MCP server "<name>" is shut down`.
  An HTTP request that is still connecting to the server, or in its TLS
  handshake, is ended at once; so is the event stream of one that was
  cancelled or timed out.
  From the moment a server is closed no token refresh starts for it, and
  closing waits for one that is running, so that its new tokens are saved.
  The same holds for asking for [a provider's token](#a-providers-token).

pipy tells the server its name (`pipy`) and version, and announces one root:
the session directory as a `file://` URI, named by its last path component.

### Server log

Log messages a server sends with `notifications/message` are appended to
`mcp.log` in the config home, one per line:

```text
2026-10-12T08:30:05.120Z [docs] warning db: slow query
```

The level is `info` when the message has none, the logger name is left out
when there is none, data that is not text is written as JSON, and further
lines of a message are indented by four spaces. When the file is larger than
5 MB it is renamed to `mcp.log.1`, replacing an earlier one, before the next
line is written. A line that cannot be written is dropped. The text comes
from the server; pipy creates the file readable by its owner only.

Differences from Pi in connections:

- Config values with `${NAME}` follow Pi's current rules. pipy's API key
  settings still use the older rule (a whole value that is the name of a
  variable); the two are separate.
- A failed refresh of the tool list is recorded only for the connection that
  is current. In Pi a refresh that fails after the connection was replaced
  still sets the error.
- A change of the tools or resources that the server announces while it
  connects is listed once it is connected. Pi lists at once and drops that
  listing when it ends before the connect has finished.
- A caller waiting for a connect stops waiting when its call is cancelled;
  the connect goes on for the other callers.
- Messages of failures come from Python: a missing executable is reported as
  `[Errno 2] No such file or directory: '<command>'`.
- The stderr tail is 2000 characters, not 2000 UTF-16 units, and a JSON
  number such as `1.0` in log data is written `1.0`, not `1`.
- `mcp.log` is created with mode 0600.

## Server tools

How a server's tools become pipy tools, and what the model and a script see
of a tool's result.

### Names

A tool is named `mcp__<server>__<tool>`, with every character other than
letters, digits and `_` replaced by `_`: the tool `get.item/v2` of the server
`my-server` is `mcp__my_server__get_item_v2`. The name is also what a
codemode script calls, `tools.mcp__my_server__get_item_v2(...)`.

- A name longer than 64 characters is cut and ends in `_` and eight
  hexadecimal digits computed from the server and tool name.
- When two tools of a server would get the same name (`a-b` and `a_b`), both
  get such a suffix, whatever their order in the server's list. When one of
  them disappears from a later list, the other has its plain name again.
- A name that one tool had in a session is never given to a different tool,
  of this or another server; the other tool gets the suffix instead.

The tools of a server form the namespace `mcp__<server>` (with `-` written
as `_`), which also answers to the server's name. It carries the configured
`description` and the server's instructions.

### What a tool declares

- Description: the server's description without surrounding whitespace, else
  the tool's title, else the title in its annotations, else
  `MCP tool <tool> from server <server>`.
- Input schema: the server's, with `type: "object"` and `properties: {}`
  added when they are missing. Everything else is passed on unchanged.
- Annotations: `readOnlyHint`, `destructiveHint`, `idempotentHint` and
  `openWorldHint` where the server gives a boolean.
- Exposure: `direct` and `hidden` as configured. `codemode` and `deferred`
  both give a tool that scripts can call and that the `codemode` description
  does not list.
- Result type: every tool declares the result a script receives,
  `{content, structuredContent?, isError?}`. `content` is a list of blocks
  with `type` and, depending on the type, `text`, `data` and `mimeType`;
  `structuredContent` has the tool's own output schema when it declares one.
  The type is written out in the tool's declaration.

### What the model sees

- Text blocks are shown as text. A result without content blocks shows its
  structured content as JSON.
- A resource link is shown as
  `[Resource <uri> "<title or name>" (<mime>, <size>): <description>. Read
  it with read_mcp_resource (server "<server>")]`; the parenthesis and the
  description appear only when the server gives them, and the last sentence
  only when the [resource tools](#use-resources) reach the server.
- An embedded resource with text is shown as that text. One with binary data
  of a text type (`text/*`, `application/json`, `+json`, `+xml`) is decoded
  as UTF-8. Other binary data is saved to a file in the temp directory, named
  with the extension of the resource's URI or `.bin`, and shown as
  `[Binary resource <uri> (<mime>, <size>) saved to <path>]`, or
  `... could not be saved: <reason>]`.
- Audio is shown as `[audio <mime> omitted]`.
- A result the server marks with `isError` is an error. Without any text it
  reads `MCP tool <server>/<tool> returned an error`.
- A call that fails before there is a result (the server cannot be
  connected, the request times out, is cancelled or is answered with an
  error) is an error with that message.
- A progress notification of a running call is a partial result, as in Pi:
  its text is the message, else `Progress <p>` or `Progress <p>/<total>`,
  and its details are `{server, tool}`. Each one replaces the previous one.
  JSON and RPC clients get it as the `partialResult` of
  `tool_execution_update`, an extension's `ctx.execute_tool` caller through
  `on_update`; the call's row shows it as a line of live output.

Text of more than 20 KB (all text of the result, joined by newlines, in
UTF-8) is replaced by its first and last 10 KB, cut between characters, with
the number of characters left out in between:

```text
Warning: truncated output (original token count: 12345)
Total output lines: 3000

line 1
line 2
<the rest of the first 10 KB>…29012 chars truncated…<the last 10 KB>
line 3000

[Full output: /tmp/pipy-mcp-0123456789abcdef.txt (read it with offset/limit)]
```

The full text is in the named file, which pipy creates readable by its owner
only. The token count is the size in bytes divided by four. When the file
cannot be written the last line is `[Could not save the full output:
<reason>]`. The result's details are `{server, tool}`, plus `fullOutputPath`
when the file was written.

### How a call is shown

In the terminal a call to a server tool is a row titled `<server>/<tool>`,
with the names as the server and its configuration give them
(`my-server/get.item/v2`, not the pipy name). A character of a name that
is not printable, such as a control character, is shown as a space.

- Collapsed, the arguments follow the title as `key=value` pairs with JSON
  values, cut to 100 characters. Expanded with Ctrl+O, each argument is a
  `key: value` line below the title; a string is shown as it is, anything
  else as indented JSON.
- A collapsed result shows its first 5 lines, counted after wrapping to the
  width of the row, because a result is often one long line of JSON. Below
  them is `... (<n> more lines, ctrl+o to expand)`, and
  `Full output: <path>` when the text was shortened and saved to a file.
  Expanded, the row shows the whole text. A result without text adds
  nothing to the row.
- An error is shown in the error colour.
- While a call runs, the row shows the last progress line.

A call whose tool is not registered is shown the same way: in a resumed
session before the server connected, when it never connects, and for a tool
the server no longer has. Its title then comes from the pipy name, split at
the first `__` after `mcp__`: `mcp__my_server__get_item_v2` is shown as
`my_server/get_item_v2`. The resource tools have rows like any other tool
without a renderer of its own.

A script's calls to server tools are lines inside the `codemode` row, like
its calls to built-in tools, under the tool's pipy name.

Without the terminal UI, the call's line is the same title with the
collapsed arguments; the result is printed like any other tool's.

An HTML export (`/export`, `pipy --export`, `/share`) shows a call to a
server tool as the same row: the title with the collapsed arguments, and the
result with its first 5 lines, which a click expands. `pipy --export` has
no session's tools, so there the title comes from the pipy name; `/export`
and `/share` use the session's titles and renderers. See
[export](export-distribution.md#artifact-shape).

### What a script sees

A script gets the whole result as the server sent it, without `_meta`:
`content` with every block unchanged, `structuredContent` and `isError`. It
is never shortened, and a result with `isError` is returned, not raised. A
call that fails before there is a result raises `ToolError`.

### Images in results

An image block of a result (`{"type": "image", "data", "mimeType"}`) and an
embedded resource whose `blob` has an `image/` type reach the model as
images, between the text blocks where the server put them. The same holds
for an image resource read with `read_mcp_resource`. As in Pi, an image
that is too large is scaled down, one of another type is converted to PNG,
and `images.blockImages` keeps all of them from the model; see
[providers](providers.md#size-of-tool-result-images-and-images-settings). A
block without data or without a type is named in a text line,
`[image <mime> without data omitted]`. Images do not count toward the 20 KB
limit of the text and follow the shortened text when it is cut.

How a provider is sent the image, and what a model without image input gets
instead, is described under
[providers](providers.md#thinking-images-and-current-limits). In the
transcript the image is drawn after the row when the terminal can draw
images, and otherwise named in a line `[Image: [image/png] 640x480]` after
the text, see [images in tool results](tui-workflow.md#images-in-tool-results). The session file stores the image, so a resumed session sends it
again, and the file grows by the size of every image.

A script that calls the tool gets the image block in `content` (or the
`blob` of a resource); what the model sees of it is up to the script.

A provider that rejects an image that could not be processed (data that is
not an image, or Pillow is not installed) rejects the request, and because
the result is stored, every later request of the session. Pi behaves the
same.

Differences from Pi in tools:

- A tool whose input schema declares a type other than `object` cannot be
  declared by pipy. Pi registers it as it is.
- Arguments are converted and checked as Pi's `validateToolArguments` does
  for a server's schema (an optional `null` is dropped, `"3"` becomes `3`
  where the schema asks for a number), but by pipy's own validator. It
  checks what Pi's validator checks except `unevaluatedProperties`,
  `unevaluatedItems`, dynamic and remote references, references under a
  nested `$id` and the formats
  `hostname`, `idn-hostname`, `idn-email`, `iri`, `iri-reference`, `url` and
  `regex`, and its patterns are Python regular expressions; the server
  remains the authority for those.
- In the terminal, progress is added to the call's live output line by
  line; Pi's row replaces the call's preliminary result. The call's row
  shows the last line, so a progress message of several lines shows only
  its last one. JSON, RPC and `on_update` get Pi's partial result.
- The row of a call is drawn by pipy itself, and a call to
  `mcp__<server>__<tool>` gets it also with MCP turned off. In Pi the MCP
  extension's renderers do it, so with `--no-mcp` such a call in a resumed
  session has the generic row. An extension can replace the row with
  `api.register_tool_renderer` (see
  [tool rendering](extension-api.md#tool-rendering)), but cannot call and
  wrap pipy's row as it can wrap Pi's renderers.
- A resource link without a `uri` or `name` is shown as
  `[unsupported MCP content resource_link]`.
- The message of a failed call is cut to 20 KB like a result; nothing is
  saved for it. Reasons for a failed save are Python's.
- A lone surrogate in text from a server is shown to the model as U+FFFD.
- A name with a suffix that is already another tool's name, or a tool a
  server lists twice, gets a different suffix. In Pi the name changes hands.

## Conformance

pipy's MCP client is checked against the official
[MCP conformance suite](https://github.com/modelcontextprotocol/conformance),
the client scenarios of version `0.2.0-alpha.11` for the protocol versions
`2025-03-26`, `2025-06-18` and `2025-11-25`. The suite runs a small driver
that connects with the same code a session uses for an HTTP server and signs
in as `/mcp login` does, with a simulated browser. Every check passes
except in three scenarios, which fail the same checks in Pi:

- `elicitation-sep1034-client-defaults`: pipy does not support elicitation.
- `auth/basic-cimd`: without `oauth.clientRegistration: "cimd"` pipy
  registers a client and does not identify with a
  [Client ID Metadata Document](#oauth-settings).
- `auth/scope-retry-limit`: the suite's checks pass; the driver's simulated
  user gives up after three sign-ins, by design, since pipy itself does not
  limit how often you may sign in.

In a checkout, `just mcp-conformance` runs the suite and compares the result
with the committed baseline. It needs Node's `npx` and, the first time, the
network, so it is a manual check and not part of `just check`. `scripts/mcp_conformance/README.md` has its options.

## What pipy does not support

Parts of MCP that pipy does not implement. Pi does not implement the first
six either.

- The legacy SSE transport. An entry of that type is a configuration error.
- Elicitation and sampling: pipy announces neither capability, and answers
  such a request from a server with "method not found".
- Prompts. pipy does not list or get a server's prompts.
- Resource subscriptions. pipy reads a resource when a tool asks for it and
  follows changes of the list, not of a resource's content.
- MCP Apps. Resources for them are left out of listings, see
  [use resources](#use-resources).
- The stateless protocol version `2026-07-28`. pipy speaks `2025-11-25`,
  `2025-06-18`, `2025-03-26` and `2024-11-05`.
- Windows. Starting and stopping server processes is written for POSIX
  systems and is tested on macOS and Linux only.
- A built-in Client ID Metadata Document. `clientRegistration: "cimd"`
  works with documents you host, see [OAuth settings](#oauth-settings).
- Proxies. HTTP servers and the OAuth requests connect directly: pipy
  ignores `HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY` for them and has no
  `httpProxy` setting, which Pi has. An embedder can pass the HTTP
  transport its own `fetch`, see
  [what exists as a library](#what-exists-as-a-library).

## What exists as a library

The package `pipy_harness.native.mcp` is synchronous and uses only the
standard library. Of it, the SDK surface (`pipy_harness.sdk`) has
`McpOptions`; the types its fields take are imported from the modules
below.

| Module | What it does |
| --- | --- |
| `protocol`, `transport` | JSON-RPC message checks, error types, the protocol versions pipy accepts (`2025-11-25`, `2025-06-18`, `2025-03-26`, `2024-11-05`), conversion of MCP content blocks to text and images, and an in-memory transport pair for tests. |
| `client` | `McpClient`: the `initialize` handshake, requests with timeouts, progress and cancellation, answers to `ping` and `roots/list`, notifications, and paginated `tools/list`, `resources/list`, `resources/templates/list`, `tools/call` and `resources/read`. |
| `stdio` | Starts a server process in its own process group and exchanges newline-delimited JSON with it. It keeps the last 64 KiB of stderr and, on close, closes stdin, then sends SIGTERM and SIGKILL to the group until the server exited and its stdout and stderr closed. A start that cannot start one of the transport's threads fails with that error and kills the server, and a close then returns. POSIX only. |
| `sse`, `http` | The streamable HTTP transport: POST per message with JSON or SSE answers, the session id, the server-to-client GET stream, and resumption of a broken response stream with `Last-Event-ID`. As in Pi, a notification or a response is sent when the server accepted it, with no deadline: `StreamableHttpTransportOptions(send_timeout_ms=...)` sets one, and `close()` ends the wait. A transport that is given an auth provider sends its token, and hands it a request the server rejected, as described under [the credentials file](#the-credentials-file). A JSON answer is read whatever its size; the message limit (`max_message_bytes`, 16 MiB) is for one event of a stream. |
| `http_fetch` | How the HTTP transport sends a request. `StreamableHttpTransportOptions(fetch=...)` takes a function that is called with every request of the transport (`McpHttpRequest`: method, URL, headers, body, the request's cancel token and the time limit for connecting) and returns the answer (`McpHttpResponse`) before its body is read. Pass one for a proxy, another TLS setup or a network of your own; it follows redirects itself. The module text says what such a function has to do. Without the option the transport uses `create_default_fetch()`, which asks for `gzip` and `deflate` and decodes them. |
| `content_coding` | Decoding of `gzip` and `deflate` answers by the rules of Node's `fetch`, shared by the transport's default fetch (bodies decoded as they are read) and the OAuth fetch (whole bodies). |
| `config` | Validation, loading and editing of `mcp.json`, as described under [configure servers](#configure-servers). |
| `config_values` | `${NAME}` and `!command` in config values. |
| `connection` | `McpServerConnection`: one configured server with its state, tools, resources and instructions, as described under [server connections](#server-connections), its `provider_token` function for a server with [`auth`](#a-providers-token), and the resource requests (`read_resource`, `resources_page`, `all_resources` and the two for templates). |
| `log` | The `mcp.log` writer. |
| `options` | `McpOptions`: what a program that embeds a session may replace of its MCP support, see [MCP in an embedded session](#mcp-in-an-embedded-session). |
| `tools` | Names, definitions and tool ports for a server's tools, and the conversion of results, as described under [server tools](#server-tools). |
| `resources` | `create_mcp_resource_tools`: the three [resource tools](#use-resources) over the servers a function returns at call time; `is_mcp_app_resource`. |
| `manager` | `McpManager`: the servers of one session. It starts the connections, registers their tools and the resource tools as the session's MCP tools after every change, resolves a tool's server when a call runs, waits for chosen servers (`wait_for_servers`), writes the startup report, and closes everything at the end. `reconnect`, `set_enabled` and `set_exposure` change a server while the session runs and save the last two to `mcp.json`. `sign_in` signs in to a server and connects it again, `sign_out` deletes its credentials, and `take_signed_in` with `reconnect_servers` picks up a sign-in made elsewhere. `close` cancels running sign-ins. `describe_state` gives a server's short state. |
| `commands` | `McpCommand`: [the `/mcp` command](#the-mcp-command), with `format_status` and `complete_mcp_arguments`. |
| `manager_menus`, `manager_flow` | [The `/mcp` manager](#the-mcp-manager) without its drawing: the menus as values built from the servers' status (`servers_menu`, `server_menu`, `tools_menu`, `exposure_menu`), and `McpManagerFlow`, which decides what a choice does and shows the screens through an `McpUi` object. `McpBackgroundActions` runs the changes the manager does not wait for. The terminal view is `pipy_harness.native.ui.components.mcp_manager_view`. |
| `shell_cli` | `run_mcp_command`: [the `pipy mcp` commands](#the-pipy-mcp-commands). |
| `readiness` | `McpReadiness`: which servers the first prompt and a tool call wait for, as described under [waiting for servers](#waiting-for-servers). |
| `discovery` | `McpDiscovery`: activates `codemode` and `tool_search` for the configured exposures and warns when neither is active, as described under [control tool exposure](#control-tool-exposure). |
| `oauth` | The parts of an OAuth sign-in, described under [the OAuth library](#the-oauth-library). A connection uses the flow to refresh tokens, and the sign-in runs it. |
| `credentials` | `McpOAuthCredentialStore`: the file that keeps the OAuth state of servers, and `McpServerAuthProvider`: the auth provider that sends a server's stored token and refreshes it. Both are described under [the credentials file](#the-credentials-file). Sessions and the `pipy mcp` commands create them for the config home. |
| `sign_in` | `sign_in_mcp_server`: [the sign-in](#sign-in-with-oauth) to one server, with the loopback callback server, a prompt object that shows the authorization URL and asks for a pasted redirect URL, and a cancel event. `/mcp login` (through the manager) and `pipy mcp login` run it. |

### The OAuth library

`pipy_harness.native.mcp.oauth` holds the parts of a sign-in to an HTTP MCP
server. A connection uses the flow to refresh a stored token
([sign-in with OAuth](#sign-in-with-oauth)), and `/mcp login` and
[`pipy mcp login`](#log-in-and-out) sign in with it. A server with `auth`
uses none of it ([a provider's token](#a-providers-token)). This section
describes what the modules do for those who read or build on the code.

| Module | What it does |
| --- | --- |
| `types`, `errors` | The OAuth documents (server metadata, client information, tokens) with their checks, and the error types. |
| `fetch` | The HTTP client of the library, with a 1 MiB limit on a response body. The fetch the other modules use by default has no time limit; `create_oauth_fetch(timeout_ms=...)` makes one that has. A call with `discard_unless_ok=True` returns a response whose status is not 2xx at its headers, with an empty body, and does not wait for the body; discovery makes its requests so, as Pi's discovery cancels such a body, so a miss whose body stalls does not hold discovery up. A fetch passed to the library takes this argument too. |
| `discovery` | Parsing of `WWW-Authenticate`, and discovery of protected-resource and authorization-server metadata with the issuer check. |
| `flow` | `authorize_mcp`: one pass of the authorization code flow for a provider. Also the single steps: `register_client`, `start_authorization`, `exchange_authorization_code`, `refresh_authorization`, and `step_up_scope`. `adapt_oauth_provider`: the auth provider of an HTTP transport for any provider. |
| `provider` | `McpOAuthProvider`: the provider the flow is run with. It keeps one server's client registration, tokens, PKCE verifier, `state` value and discovery result as one document in a store its caller supplies. |
| `callback` | `OAuthCallbackServer`: the local HTTP server the browser is redirected to at the end of a sign-in. |
| `page` | The HTML pages that server shows. |

The flow (`authorize_mcp`) returns `AUTHORIZED` when the provider holds
usable tokens and `REDIRECT` when it handed the provider an authorization
URL for the user to open; the caller then calls it again with the code of
the authorization response.

- It uses the provider's stored discovery result or runs discovery and
  stores the result. When the caller passes the URL of the authorization
  server's metadata, that document is used and nothing is stored.
- The client is the stored one, else a Client ID Metadata Document the
  provider offers, else one from dynamic client registration. A server
  without a registration endpoint fails with `Authorization server does not
  support dynamic client registration`.
- The requested scope is the one the caller passes, else the
  `scopes_supported` of the protected-resource metadata, else the scope of
  the provider's client metadata, else none.
- The authorization URL carries `response_type=code`, `client_id`, a PKCE
  S256 challenge, `redirect_uri`, `state`, `scope`, `resource`, and
  `prompt=consent` when the scope includes `offline_access`. A server whose
  metadata rules out the code response type or S256 is refused.
- A token request goes only to an `https` endpoint or to one on a loopback
  host; otherwise the flow fails with `Refusing to send OAuth credentials to
  non-HTTPS endpoint <url>`. The client authenticates with the method it was
  registered with when the server supports it, else with the first of basic,
  post and none that fits the client and the server.
- A code is exchanged only when the `iss` of the authorization response
  matches the server's issuer, if the response has one or the server's
  metadata says it sends one (RFC 9207).
- With a stored refresh token and no code, the tokens are refreshed. A
  refresh the server answers with `server_error`, or that fails without an
  OAuth error from the server (a network failure, a time limit, an answer
  that is no token document), leads to a new authorization. A cancelled
  flow, an insecure token endpoint and other OAuth errors are raised.
- When the server answers a token request with `invalid_grant`, the provider
  is told to forget its tokens, and with `invalid_client` or
  `unauthorized_client` everything it stored; the flow then runs once more.
- A token answer without `scope` is stored with the requested scope. A
  refresh answer without `scope` or without a refresh token keeps the old
  one.

`adapt_oauth_provider(provider)` connects a provider to the HTTP transport
(`StreamableHttpTransportOptions(auth_provider=...)`), as Pi's
`adaptOAuthProvider` does. A program that builds on the library uses it
with a `McpOAuthProvider` and a `MemoryOAuthStateStore` or a store of its
own:

- The transport sends the provider's access token.
- After a 401 the flow runs and refreshes the tokens. When the user has to
  authorize, the request fails with `McpOAuthAuthorizationRequiredError`
  and the provider has been handed the authorization URL; the program
  waits for the authorization response, calls `authorize_mcp` with its
  code and connects again.
- A 403 whose challenge reports `insufficient_scope` goes to the
  authorization at once, for the scopes granted so far and the challenged
  ones; the stored tokens stay until then.
- Rejected requests share one run of the flow, and a request whose token
  another request already replaced is sent again without a refresh, so a
  rotating refresh token is used once.
- The flow's requests go through the library's fetch, or the one passed as
  `adapt_oauth_provider(provider, fetch=...)`; they have no time limit
  unless that fetch sets one.

pipy's own connections do not use it: they use the
[credentials file](#the-credentials-file) and its refresh lock.

The provider (`McpOAuthProvider`) binds its document to one server URL: a
document stored for another URL counts as empty and is replaced by the first
write. Its `state` value is 32 random bytes in hex. The store in the
library, `MemoryOAuthStateStore`, forgets everything with the process; the
one that keeps a document is [the credentials file](#the-credentials-file).
The provider locks its own reads and writes; it does not lock a store shared
with another provider or another process.

The callback server (`OAuthCallbackServer`) listens on `127.0.0.1`, on a
free port or a given one, at the path `/callback`, and can be given more
paths. A caller registers the `state` value of a sign-in and waits for the
request that carries it.

- A request to another path is answered 404, and one without a registered
  `state` 400 `Invalid or expired OAuth state`.
- A request with an `error` parameter fails the wait with the error's
  description, or its code when there is none. One without a code is
  answered 400 and fails the wait, and a
  response on a path other than the one the wait named fails it with `The
  authorization response arrived on another redirect URI`.
- A wait ends with `OAuth callback timed out` after five minutes, or the
  limit the server was made with.
- The page is plain text unless the caller passes a function that renders
  it. `page.render_sign_in_page` gives the HTML pages of a sign-in: `Signed
  in to the MCP server. You may now close this page.`, or the failure's
  message and details.

### The credentials file

`pipy_harness.native.mcp.credentials` has the store that keeps OAuth state
on disk, `McpOAuthCredentialStore`, and the auth provider that uses it for
the requests to a server, `McpServerAuthProvider`. A session and `pipy mcp
list` create both for the config home and give them to the connections of
servers that [sign in with OAuth](#sign-in-with-oauth). The first sign-in
creates the file.

The file is `mcp-auth.json` in the directory of the user-level `mcp.json`,
readable and writable only by you. It is one JSON object with one entry per
server, the state document of that server's provider. The key of an entry
is the namespace of the server's tools and its URL,
`mcp__<name>|<url>`, so:

- two servers with the same URL and different names have separate entries
  and sign in separately;
- a server that has the same name and URL in the user-level and a project
  `mcp.json` has one entry;
- names that differ only in `-` and `_` are the same server.

An entry whose key is the URL alone was written by an older Pi. The first
server with that URL whose store loads it takes it over under its own key;
other servers with the URL sign in again. `tokens` reads such an entry
without moving it, and `remove` deletes it when the server has no entry of
its own.

`for_server(name, url)` gives the store of one server, which a provider is
created with; `tokens(name, url)` reads a server's tokens and
`remove(name, url)` deletes its entry and says whether there was one. It
holds the server's refresh lock (below) meanwhile, so a token refresh that
is running does not store the tokens again after a sign-out. When a
refresh holds that lock for the whole wait, `remove` deletes the entry
without it, as Pi always does, so a sign-out always completes; that
refresh may then store its tokens again. A
write locks the file, reads it again and replaces it as a whole, so entries
written by another process are kept. A read takes no lock and creates
nothing: looking for the token of a server nobody signed in to leaves no
file behind. A file that is not JSON is an error and is left as it is.

`refresh_lock()` of a server's store is the lock a token refresh holds from
reading the tokens to saving the new ones, so that two processes never use
one refresh token twice. It is a file `mcp-auth-refresh-<hash>` next to the
credentials file that exists only while the lock is held or waited for. A
waiter tries every 100 ms and gives up after 25 seconds.

The auth provider (`McpServerAuthProvider`) is what the HTTP transport of
an OAuth server is given. It never opens a browser:

- Every request carries the stored access token; without one it carries
  none.
- An access token within 30 seconds of its expiry is refreshed before the
  request when a refresh token is stored. When that refresh fails, the old
  token is sent and the server decides.
- The transport hands the provider the first answer to a request with
  status 401, or with status 403 and a challenge that reports
  `insufficient_scope`, and then sends the request once more. For a 401 the
  provider refreshes the tokens. It raises `MCP OAuth authorization requires
  user interaction`, which fails the request, when the challenge asks for
  more scope (a refresh keeps the granted scope), when no refresh token is
  stored, and when the refresh ends in a new authorization.
- Requests of one process share one refresh. Processes are kept apart by
  the refresh lock, and a process that finds other tokens stored than the
  ones that were rejected uses those without refreshing.
- Each request to the authorization server is limited to 15 seconds. A
  refresh is not cancelled, since its answer may carry a new refresh token
  that must be saved; `settled()` returns when no refresh is running. After
  `close()` the provider starts no refresh any more, so a connection that
  shuts down calls `close()` and then `settled()`.

Where the library differs from Pi's `@earendil-works/pi-mcp`, for those who
build on it:

- The HTTP transport's default fetch has no proxy support. It asks for
  `gzip` and `deflate` and decodes an answer in those codings, an event
  stream as it arrives; unlike Node's `fetch` it does not ask for or decode
  `br` and `zstd`. A transport that needs more is given a `fetch`, as in Pi. Redirects are followed by the rules of Node's `fetch`:
  to any origin, at most 20, with `Authorization`, `Proxy-Authorization`,
  `Cookie` and `Host` dropped for good at the first change of origin. A
  `Location` that Python's URL functions read differently from a browser
  may lead elsewhere or fail.
- A name lookup cannot be interrupted. Closing a transport does not wait
  for it, and the request opens no connection when the lookup ends.
- A fetch is not JavaScript's: it takes one request object and returns an
  object with `status`, `header(name)`, `read(limit)`, `chunks()` and
  `close()`, and it is handed a cancel token instead of an abort signal.
- The OAuth fetch follows redirects by the same rules of Node's `fetch`,
  also with a body: a registration or token request that the server answers
  with 307 or 308 is sent again where it moved. As with `fetch`, the body of
  a redirect it follows is not waited for. It asks for `gzip` and
  `deflate` and decodes an answer in those codings. It limits a response
  body to 1 MiB, compressed and decoded. It does not ask for `br` and
  `zstd` and does not decode them, and it has no proxy support.
- The OAuth flow reads URLs with the strict parser of the
  [configuration](#configuration-rules). A token endpoint that parser does
  not accept is refused like an insecure one. A registration answer that is
  not JSON, or has no usable `client_id`, is an error.
- A request of the OAuth flow that was cancelled ends the flow, also during
  a refresh.
- The OAuth provider compares server URLs without their fragment, and
  refuses a server URL with user info.
- An auth provider, also the one of `adapt_oauth_provider`, sends the
  requests of a refresh itself; Pi sends them with the fetch of the
  transport whose request was rejected.
- The refresh lock of the credentials file is a `flock`. The lock of a
  process that died is free at once; Pi takes such a lock over after 20
  seconds. Deleting a server's credentials waits for that lock and holds
  it, unless the wait times out; in Pi a refresh that ends after a
  sign-out stores the tokens again.
- The callback server does not wait for open browser connections when it is
  closed: it gives a page that is being sent two seconds and then drops the
  connections. Registering a wait on a closed server fails at once. A
  page-rendering function that raises gets the plain-text page sent instead.
- The sign-in pages have Pi's layout without its logo.
- The sign-in registers its wait for the browser before it shows the
  authorization URL. Its prompt for a pasted redirect URL runs on a thread
  of its own and is given an event instead of an abort signal. A pasted URL
  of a scheme other than `http` and `https` is refused as not matching the
  redirect URI.
- `McpRequestOptions` has `on_settled`, which Pi's options do not have: it
  is called when a request ends, in the order in which a client's requests
  end. A connection uses it to keep the tool or resource listing that ended
  last.
- A line from a stdio server that is longer than the message limit (16 MiB) is
  skipped to its end and reported once.
- Windows process handling is not ported.
