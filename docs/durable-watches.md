# Durable watches and views (DE28)

A durable Session shows committed state to code that follows it: an
observer or a watch of one document, and, in later slices, a conversation
view and the task graph. They show committed state only, including a
deferred commit once memory adopted it and before Storage has it. This page
describes what is implemented; see the
[work orders](specs/2026-12-07-durable-de28-slices.md).

Code: `src/pipy_harness/native/durable/document_observers.py`.
Pi reference: durable 1.5.0, spec §9.1, `session/session.ts`
(`observeDoc`, `#observeDocument`, `#attachDocument`, `#hold`).

## Document observers (DE28a)

```python
class Progress:
    def advance(self, call, context):  # call: WatchValue
        render(call.value.thaw())

    def end(self, end):  # end: WatchEnd
        ...

observation = session.observe_doc(PROGRESS, Progress(), task_id=task_id)
if observation is not None:
    render(observation.value.thaw())
    ...
    observation.detach()
```

`Session.observe_doc(token, observer, *, conversation_id=None,
task_id=None, key=OMITTED, cancel=None)` and `aobserve_doc(...)` attach a
synchronous observer to the document at that address. They return a
`DocumentObservation` with the committed `value` (an `OwnedJson`) and
`detach()`, or `None` when no document is there; attaching never creates
one.

- **Atomic.** The attachment runs on the Session line: its value includes
  every commit before it, and every later change reaches `advance`.
- **When.** A stored commit reaches observers at its publication, before
  host commit observers (`observe_commits`). A deferred commit reaches them
  when memory adopts it, before it is stored; its later store gives them
  nothing, while host commit observers see what Storage got. A crash can
  lose a held value an observer was shown.
- **What.** Each call is `WatchValue(value, ops, retired)`: the newest value
  and the operations that turn the previous value into it. The observer
  follows its address: a retirement gives `retired=True` with the last value
  it was given and no operations, and a document created at the address later
  arrives whole as `[["r", value]]`. A commit that retires the document and
  creates it again gives both calls; a commit that changes it and retires it
  gives the retirement only. A value written by a token of another
  definition version arrives whole; a base that only migrates gives nothing.
  `context` is always `None`.
- **Ends.** `end` comes once, as `WatchEnd(kind, error)`: `failed` with
  `RuntimeError("session closed")` when the Session closes (at its seal; a
  commit that settles during close gives nothing), `failed` with the error
  that failed the Session, `ended` right after the retirement call of the
  commit that makes a task document's task terminal, and `listener_error`
  for a fault. `detach()` is idempotent, gives no end, and nothing follows
  it, not even the rest of a commit underway.
- **Faults.** `advance` runs inside the commit's publication: record the
  change and return, without awaiting or calling the Session (a Session call
  from there raises `ReentrantSessionCall`). An observer that raises, or
  whose returned awaitable raises, is reported as `listener_error`, detached
  and ended `listener_error`; the commit and the other observers go on. An
  `end` that raises is reported. A process-control exception fails the
  Session.
- **Cancellation.** A cancelled `cancel` view raises `WaitCancelled` when
  the line is granted or after the load; cancelling the task that awaits
  `aobserve_doc` before the attachment attaches nothing.
- **Memory.** The observed incarnation stays in the document cache
  ([retention](durable-document-history.md#document-cache-retention-de27e))
  until it retires or the observer detaches; a retired address pins
  nothing and keeps no value. A detached observer is referenced by nothing
  of the Session.
- **Reopen.** Observers do not survive the process. A Session over a
  reopened store starts its observers at the stored value.

Native differences: a `detach()` on another thread does not stop a call the
line thread already started (Pi is single-threaded); attachment
cancellation uses a `CancelView` instead of an aborted context.

Watches (`watch_doc`, DE28b), the conversation view (DE28c/d) and the task
graph view (DE28e) are not implemented yet.
