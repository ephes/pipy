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
| DE21b | `registry.py`, `agent.py`: extension registry (ordered install, replace in place, uninstall, snapshots, listeners), duplicate and reserved definitions, the `pi.agent` conversation document with `configure` and `add_tools`, host settings resolution and agent resolution (selected extensions, ordered tools and sections, wrappers, `tools`/`modelTools`, deferred tools, callers). | Planned |
| DE21c | Generation and tool tasks read the agent: sections and tools resolved at the phase snapshot become `pi.system` entries in the prepare commit; the request offers exactly those tools; a model call resolves among the agent's offered tools at execute time and otherwise settles `tool_unavailable`. A prepared request keeps its model and cutoff. | Planned |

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
