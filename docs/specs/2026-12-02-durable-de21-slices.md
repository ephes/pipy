# DE21 — durable registry and agent configuration

Target: Pi durable `v1.5.0` (`f9a26365568127461c47a07a37dcb42c140a3ac5`),
`packages/durable/src/harness/{registry,agent}.ts` and the tests
`harness-registry`, `harness-callers` and `harness-host-inputs`. Plan row
[DE21 / DE20](2026-10-19-durable-execution-plan.md#milestone-b-complete-scheduling-queues-policies-and-observation),
parity rows P20 and P24. Both stay OPEN until DE23/DE24 and the pinned
comparison close them.

Paths below are relative to `src/pipy_harness/native/durable/`.

| Slice | Scope | Status |
| --- | --- | --- |
| DE21a | `generation.py`, product admission: seed anchors (a request's own `system_messages`) are checked against the authorized tools like transcript anchors; the product refuses a template that would fail that check, and the product fixtures declare the tool they offer. | Implemented |
| DE21b | `registry.py`, `agent.py`: extension registry (ordered install, replace in place, uninstall, snapshots, listeners), duplicate and reserved definitions, the `pi.agent` conversation document with `configure` and `add_tools`, host settings resolution and agent resolution (selected extensions, ordered tools and sections, wrappers, `tools`/`modelTools`, deferred tools, callers). | Implemented |
| DE21c | Generation and tool tasks read the agent: sections and tools resolved at the phase snapshot become `pi.system` entries in the prepare commit; the request offers exactly those tools; a model call resolves among the agent's offered tools at execute time and otherwise settles `tool_unavailable`. A prepared request keeps its model and cutoff. | Implemented for generation (both delta-review points decided 2026-12-02); execute-time tool resolution, model selection and product wiring open |

## DE21a acceptance

`tests/durable/test_context_generation.py` checks seed anchors in the pure
request preparation: a seed anchor that declares an unoffered tool, leaves an
offered tool undeclared or declares one name twice faults; a matching anchor
and a seed without anchors pass. A real generation over Memory and SQLite
with an unauthorized seed anchor faults before any provider call. Without the
change five of these cases fail.

`tests/durable/test_product_values.py` creates a product session with a
template whose anchor declares an unoffered `read`, and one whose anchor
declares nothing while `rich` is offered. Both raise
`UnsupportedDurableCapability` at create and leave no store; both cases fail
without the admission check. The product and CLI fixtures that copied the
codec sample's anchor (which declares `read`) now declare their offered tool
(`seed_anchor` in `test_canonical_codec.py`).

Hidden and undeclared names are skipped as for transcript anchors, so a seed
that withholds a tool from its anchors through `hidden_tool_names` still
passes.

## DE21b acceptance

`tests/durable/test_agent_registry.py` ports `harness-registry` and the
resolution half of `harness-callers`. Registry: install, replace in place and
uninstall by name with listeners and unchanged old snapshots; every invalid
install (duplicate tool or section, bad or reserved section key, a built-in
or already held task name) raises and publishes nothing; replacing the holder
of a task name is valid; the built-in task names are always held. Settings:
a progress interval given as `None` keeps its default, object fields merge,
and a settings getter is read at every call. Resolution: default, listed and
edited selections, uninstalled names coming back, same-name replacement then
wrappers then filters, failing and renaming wrappers reported with their
extension, section order with the instructions last and unwrapped, hooks in
extension order, callers, `modelTools` narrowing that cannot re-enable a
disabled tool, and deferred tools loading in load order.

The `pi.agent` cases run over Memory, SQLite and a SQLite reopen:
`configure` replaces, clears and keeps fields; each refused change (bad
`maxTurns`, thinking level, edit part, list type, model or `cwd`) writes
nothing; `add_tool_names` covers every stored form and offers the added tool;
a task-owned conversation copies its owner's agent at creation. Without the
new modules the test file does not import.

Review round 1 added failing-first cases: a refused change caught inside
the commit, or one with a `str` subclass, mapping or set, writes nothing and
creates no document; `aconfigure` works in an async commit; names compare by
UTF-16 identity (a surrogate pair removes its supplementary character);
mutable tool registrations are refused at install and dropped when a wrapper
returns one; deferred tools are classified by identity; one callback
subscribes once. Round 2 added: routing values that are properties or
missing, list-backed extension parts and inexact wrapper targets or hook task
names are refused at install, and hooks match task names by UTF-16 identity.
Round 3 added: routing values are captured when a snapshot is built (a
later change of a computed `callers` does not change that snapshot's offer),
a missing or inexact routing value is refused, a configured draft resolves
like its snapshot (an empty `modelTools` list offers nothing), and
`add_tool_names` takes any ordered sequence. These round-3 fixes were not
reviewed again (review budget of three rounds).

Native creates no forks through the Session today, so the `asOf` fork policy
of `pi.agent` is set but exercised only by the document layer's own tests.
Hooking `copy_owner_agent` into conversation creation and feeding the
registry's tasks to the scheduler are left to DE21c and DE23.

## DE21c acceptance

`tests/durable/test_agent_generation.py` runs real generations with an
agent source over Memory and SQLite: the agent's sections (instructions last)
and offered tools become one `pi.system` entry before the assistant, and the
saved request, its system prompt and the wire body offer exactly those tools
in the agent's order; a second round with an unchanged agent appends no
further entry; a call to a tool the request did not offer settles
`tool_unavailable` without running it; `tools` disables a tool that
`modelTools` names; a tool the seed does not authorize is never offered; a
configured model other than the generation's faults before the provider; a
`configure` committed while the first request is in flight leaves that
request's offer unchanged and widens the next one; a failing section is
reported with its extension. Without the change all 18 cases fail; without
the tool-admission change the four cases with an unoffered call fault,
because the scheduler checked the round's children against the task input
instead of the round's saved request.

Review round 1 added failing-first cases: tool admission refuses a saved
request that offers a tool beyond the task input or with another declaration;
a reset committed while sections render ends the run with nothing to answer
and no entry; an agent without system messages sends an empty prompt; an
earlier wider offer no longer faults a narrower seed in the same
conversation (the old declaration is hidden and removed). Two more cases pin
that registry metadata beyond the model declaration is still offered and that
settings are read once per prepare; they also pass on the pre-review
generation code, because those fixes live in `generation_agent.py`.

Review round 2 added failing-first cases: an updated declaration under an
offered name replaces the old one without faulting (the old declaration is
replaced in the request's system messages); a reset and a new input
committed while sections render make them render again, so one complete
baseline follows the reset; a failing section keeps text committed while it
rendered; a registry copy with another schema mode is still offered. All
eight fail on the round-1 code.

Review round 3 (the last of the budget) found two more defects, fixed with
failing-first cases but not reviewed again: on the last render a failing
section now keeps the text the writing commit's context shows, and an earlier
declaration of an offered tool is replaced in place instead of dropped, so an
in-place re-declaration keeps the tool order.

Open after DE21c, for a later slice:

- The planned `pi.system` entries are committed one commit before the request
  checkpoint (the request needs their stored records, and the provider
  settings are prepared outside a transaction in between); Pi appends them in
  the checkpoint's commit. Aligning means predicting the entry records and
  moving settings preparation before the writing commit; not a small change,
  so it stays open.

Carried onto main after DE19c: the agent path reads, renders and appends on
a linked retry's run cut (`_context_rows` returns the cut, `_history` applies
it to the fresh and the appended context). Product stores do not pass an
agent source yet, so that combination has no test until they do.

The carry review (one round, on the new base) found four defects in the DE21
code itself. Fixed with failing-first cases: a store whose saved template
predates the seed anchor check now refuses input and continue with
`incompatible` before any write (it was admitted and faulted before the
provider); the registry checks tool names again on the routing values the
snapshot captures, once per registration object (the delta review found a
reused registration with a computed name). The delta review reported two
more points; the coordinator decided both (2026-12-02):

- Decided, implemented: when the context moved during the last of the three
  renders, `_write_system` ends the generation `failed` with reason
  `context_changed` (retryable by an operator) through the failed-run path
  and writes nothing, instead of planning on the fresh context with the
  text rendered before the change. Rendering until the context settles was
  rejected as unbounded.
  `test_a_context_moving_during_the_last_render_ends_retryable` (Memory and
  SQLite) fails without the change: the stale section text reached the
  provider. `test_the_last_render_keeps_the_newest_committed_text` now moves
  the context in the first two renders only.
- Decided, Pi parity: the baseline planner stays as ported from Pi. With a
  head marker and no `pi.system` entry after it, the baseline omits only
  `pi.system` entries; an application entry in range that carries a system
  message keeps its tool declarations, so an agent offering them in another
  order commits a baseline whose replay order faults the authority check
  before the provider. `test_a_baseline_keeps_an_application_system_message_and_stops`
  pins that (Memory and SQLite), and that the same agent offering the
  application entry's order answers. It passes before and after this slice.

The follow-up review (Sol, high, over the two carry commits and this
slice) found that rebuilding a snapshot re-read the computed names of every
retained extension, so uninstalling an unrelated extension could raise and
leave it installed. A retained extension object now keeps the routing the
previous snapshot captured
(`test_a_retained_extension_keeps_its_published_routing`, fails without the
change). Round 2 found that a new extension sharing a registration with a
retained one recaptured it first; retained routes are now taken before any
new capture (`test_a_shared_registration_keeps_its_retained_routing`, fails
on the round-1 fix). Round 3 found that install validation still read a shared
registration's live name; tool names are now checked only on the published
routing (`test_install_checks_a_shared_registration_by_its_retained_name`,
fails on the round-2 fix). This last fix was not reviewed again: rounds 2
and 3 each reported a defect introduced by the previous fix.

Open, for a later slice:

- Tool tasks do not re-resolve the agent at execute time (Pi resolves a
  model call among the agent's tools at its phase snapshot and settles
  `tool_unavailable` when it is gone). They run the construction-time
  registration whenever the request offered the tool.
- Per-conversation model, thinking level, `cwd`/env and `maxTurns` need host
  getters native construction does not have.
- Product sessions and the CLI do not pass an agent source; the product
  catalog path keeps its seed and recovery catalog.
- Nested tool calls (`callers: tools`) have no native caller yet.
