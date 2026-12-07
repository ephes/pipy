# Durable forks, reset and handoff

Status: DE30a (public conversation reset) is implemented. Harness
conversation creation, context at a fork entry, reset races, the
conversation tree and the product surface follow in DE30b–f
([work orders](specs/2026-12-07-durable-de30-slices.md)). Forks of the
store itself (document copies, as-of reads) are DE27c:
[document history](durable-document-history.md#conversation-forks-de27c).
The ordinary (non-durable) `pipy` loop, the durable product session, RPC
and the TUI are unchanged: they still refuse reset, fork and tree on a
durable store.

## Reset (DE30a)

`conversation_reset.reset(session, conversation_id, handoff=None, *,
request_id=None)` is Pi 1.5's `Conversation.reset(handoff)`. In one commit
it admits a write submission whose entry is

```json
{"kind": "pi.reset", "head": "self", "model": [<user message: handoff>]}
```

without `model` when there is no handoff. `head: "self"` makes the entry a
head marker: the conversation's context starts there, empty or with the
handoff text as its only user message (after the system baseline). The
earlier entries stay in history; a context read at one of them
(`read_context(storage, cid, at)`) still returns what the model saw then.

Admission follows the inbox rules every write follows
([inbox](durable-product-session.md)):

| Conversation | What happens |
| --- | --- |
| Idle, empty inbox | The reset is appended at once; the submission is `done` with its entry. |
| A run is working | The reset queues. At the next `postTools` boundary (after a tool round) it ends the run `unanswered` with reason `reset` and a `runFailure` record; at `final` it lands after the answer. User items queued with it run after it, in the new context. |
| Behind a queued reset | A write whose head points before it settles `unanswered`/`stale`; a display-only write queues behind it and lands after it. |

A known `request_id` returns the stored submission and writes nothing, so a
caller that lost the answer to a crash can retry. A handoff must be `str`
(`TypeError` otherwise, before anything is written).

The inbox accepts exactly this `pi.reset` shape as a host write; every
other `pi.*` kind, and a `pi.reset` with `data`, `edits`, a numeric head, an empty model or
an assistant message, stays `not_supported`. A tool's `handoff` control
(DE25b2) writes the same entry with its text. The completed projection
reads a plain reset as a head without a message.

`reset` is a synchronous module function, like `compact()` (DE29b). An
async spelling and a conversation handle method come with DE30b.

### Crash evidence

SQLite SIGKILL cuts in a child process, before and after `COMMIT`:

- An idle reset admission: before, no reset exists and a retry with the
  request ID writes one; after, the retry returns the stored submission.
  Either way the history holds exactly one reset and no provider request is
  sent.
- The final boundary placing a queued handoff reset and a follow-up: after
  resume, the history holds one reset and one follow-up run, and the
  follow-up's request, sent once, opens with the handoff message.

Tests: `tests/durable/test_conversation_reset.py` (Memory and SQLite, each
reopen with a fresh Session and owner).

## Not yet

- Pi's immediate final boundary when an idle conversation holds items a
  failed run kept (native queues the reset; DE30d).
- Harness conversation creation and the built-in documents of a fork
  (DE30b); a fork's first request and resets around a fork point (DE30c).
- The conversation tree (DE30e) and product, RPC and TUI fork/reset/tree
  (DE30f, DE42, DE43).
