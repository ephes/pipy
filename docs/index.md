# pipy documentation

## What pipy is

Pipy is a native Python coding agent with an interactive terminal UI, direct
provider integrations, model-driven tools, extensions, private product sessions,
and headless JSON, RPC, and Python SDK modes. Its primary runtime is native;
subprocess wrapping is limited to reference and capture workflows.

Product sessions contain private, full conversation content. The separate
metadata-only workflow archive supports summary-safe capture and learning and is
not the product session store. See [Architecture](architecture.md) for runtime
structure and ownership boundaries.

## Installation and first run

1. Read [How pipy works](concepts.md) for the request/tool loop and the two
   storage domains.
2. Follow the [Quickstart](quickstart.md): install from a checkout, choose an
   explicit fake smoke test or configure a real provider before the first task.
3. Learn [Sessions](sessions.md) to continue or branch your conversation, or use
   [JSON](json.md), [RPC](rpc.md), and the [Python SDK](sdk.md) for automation.

For terminal-specific preparation, see [Terminal Setup](terminal-setup.md) and
[tmux Setup](tmux.md).

## User guides

- [Using pipy](usage.md) covers interactive mode, slash commands, context files,
  sessions, and the CLI.
- [Providers and models](providers.md), [Settings](settings.md), and
  [Keybindings](keybindings.md) cover model selection and product configuration.
- [Customization](customization.md) and [Packages](packages.md) cover skills,
  prompts, themes, extensions, and trusted resource packages.
- [Sessions](sessions.md) and [Compaction](compaction.md) cover resume, fork,
  clone, tree, and long-context workflows.
- [JSON Mode](json.md), [RPC Mode](rpc.md), and the
  [Python SDK](sdk.md) cover automation and embedding.
- [Session Storage](session-storage.md) documents the separate metadata-only
  workflow catalog; [Workflow capture and sync](workflow-capture.md) covers
  recorder commands, external CLI capture, hooks, and machine sync.
- [Python codemode](codemode.md) covers installing the optional codemode
  runtime and writing scripts that call other tools.
- [MCP](mcp.md) covers MCP servers: `mcp.json`, the `pipy mcp` commands,
  `/mcp`, OAuth sign-in, tool exposure, `tool_search` and resources.

## Behavioral contracts

These documents define the behavior and parity boundaries for the major product
surfaces:

1. [Session Tree](session-tree.md)
2. [Extension API](extension-api.md)
3. [Provider Catalog](provider-catalog.md)
4. [Settings & Config](settings-config.md)
5. [Automation & RPC](automation-rpc.md)
6. [TUI Workflow](tui-workflow.md)
7. [Export & Distribution](export-distribution.md)

## Contributor planning

[Integrated planning](backlog.md) owns the current direction, thread tasks,
dependencies and commit/review workflow. Historical comparisons and completed
implementation records do not define another active queue.

The [durable execution plan](durable-plan.md) covers single-run recovery today
and the work remaining before an interactive session can use it.
