# DE22 — durable hook composition and first-writer memos

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
`packages/durable/src/harness/{scheduler,tool,generation,types}.ts`
(`hooks.each`, `HookApi`, `ToolHooks`, `GenerationHooks`) and bridge rows
U43, U45, U47 and U48. Plan row
[DE22 / DE21](2026-10-19-durable-execution-plan.md#milestone-b-complete-scheduling-queues-policies-and-observation),
parity row P25, which stays OPEN until the pinned comparison closes it.
Replay guide: [Durable hooks](../durable-hooks.md).

Paths below are relative to `src/pipy_harness/native/durable/`.

| Slice | Scope | Status |
| --- | --- | --- |
| DE22a | `hooks.py`: composition in extension order (a throw is reported with its extension, cancel propagates), `HookApi` with first-writer memos and raw `entry`/`entries` reads (U48), per-phase agent resolution, refusal of unadapted hooks. | Implemented |
| DE22b | `pi.tool`: `beforeTool` (first block wins, a throw blocks, arguments replace) and `afterTool` on every result the tool task writes (U45), run before the consuming commit. | Open |
| DE22c | `pi.generation`: `beforeProviderRequest` on every request attempt (U47); `afterRun` run-end tasks (U43). | Open |

## DE22a acceptance

`tests/durable/test_durable_hooks.py` runs a fixture task over Memory and
SQLite. Three extensions' handlers compose in order; the throwing one is
reported with its extension and the next one runs; a failing report sink
does not fail the phase. A handler that raises while the invocation is
cancelled (session close) propagates: it is not reported, the later
extension's handler does not run and the task stays pending at its
checkpoint. A hook's `memo` races the task's own `memo` on one key and both
get one winner. On SQLite a hook evaluates two contending memo candidates,
the process closes before the consuming commit, and on reopen the hook runs
again and gets the original winner, which the consuming commit stores. Hook
reads return the task conversation's raw entries and `None` for an entry of
another conversation; a bad id or a `conversationId` query raises
`TypeError`. Selections that are not mappings of names to callables, that
name another task's hook, or that name a Pi hook native has not adapted
raise `UnadaptedHook`; a phase that meets one faults with that message
before any handler runs. A generation with an agent source refuses in
prepare, before any provider request, when the agent selects a `pi.generation`
or `pi.tool` hook native has not adapted; the task faults with the hook's
name (four cases, which fail without the prepare check). Without `hooks.py`
the test file does not import.

Native keeps one deviation in the reads: `HookApi.memo(name)` returns
`None` when nothing is stored (Pi returns `undefined`), so a stored JSON
`null` and an absent memo read alike; with a candidate the result is always
the stored value.
