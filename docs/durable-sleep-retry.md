# DE17 sleep and retry

## Manual clock

The manual clock in `tests/durable/de17_clock.py` separates clock changes
from delivery. Tests can move time backwards, deliver due timers once, or
invoke a saved callback after disarm. Pi's nap sleeps at 1000 until 1500.
Early resumes at 1499 and again at 1000 leave the same deadline and zero
continuation calls. Timer delivery at 1500 or 1550 runs the continuation once.

Replay the reference program after the [pinned reference run](durable-reference.md#reproduction),
using its Node version and a fresh output directory:

```sh
uv run python scripts/durable_de17_reference.py clock "$scratch/reference" "$scratch/clock"
```

The local source checkout was at `11296003`; the runner exported and verified
Pi 1.5.0 at `f9a26365`. The JSON fixture is the captured Pi output. The native phase host accepts a millisecond clock and a foreground timer
factory. A phase reads `runtime.now()` and arms a one-shot callback with
`runtime.set_timer(callback, delay_ms)`. The returned function disarms it
on the phase loop. Host delivery may arrive from another thread. Abort, close
and invocation retirement fence a previously queued callback. A host that
throws or declines falls back to the phase loop timer and reports the first
such failure through the Session reporter.

The `poll-clock` program uses the same runner command. A faux deferred poll
starts at 1010 before the simulated SQLite host crash. A replacement host
at 1000 charges it immediately and cancels the original handle with retries
disabled. The `clock` program also delivers a disarmed invocation timer after
normal completion and records whether its callback ran.

## Sleeping records and host wake

A sleeping task stores its continuation in `state.checkpoint` and an absolute
millisecond deadline in `state.until`. A Memory read or SQLite close/reopen
preserves both across early, backwards, exactly due and late reads.

The `wake` reference program commits synthetic ordinary leaves to a paused Pi
Harness. At time 1000, sleeps until 2000 and 3000 give
`{active: false, at: 2000}`. Moving the first deadline to 1000 gives
`{active: true, at: 3000}`. The callback records which task commit the Session has
adopted through Pi’s internal commit follower. A subsequent commit with the same wake produces no callback.
The native scheduler reproduces these post-adoption transitions on Memory and SQLite.
After open's recovery commit it offers the recovered wake. Pi also emits a
transient active wake during startup. The native host samples after open.

Use `TaskScheduler(..., on_wake=callback)` when the host owns the alarm.
`scheduler.wake()` returns the current `active` flag and the earliest future
`at` even while scheduling is paused. The callback runs on the phase loop
after sampling behind the publication on the Session line. It may coalesce
changes. A throwing callback is reported and the next kick can offer the same
value again. The host calls `resume()` when its one-shot alarm fires. If the
alarm fires early, the task keeps its checkpoint and deadline. After the pass,
the native scheduler offers the outstanding deadline again so the host can
arm a replacement. Pi 1.5.0 also leaves the task asleep on early or repeated
resumes. Its `harness-sleep.test.ts` expects consecutive `onWake` values
to differ. The native callback allows a repeat for this alarm handoff. Calling
`resume()` from inside the callback requests scheduling and keeps the alarm
being offered.

For a model tool, the first
wake may request a pass to check its stored round and predecessor receipts.
A pass that finds a held round clears its active hint until the next publication
or definition change. Foreground descendants of a held owner await its release.
The projection follows the DE16k–n reconciliation: unmarked targets of a
cascade, restart abandonment or failed `failFast` wait count as pending work,
as does work captured for abandonment at open until the first enabled pass
marks it. Restart cleanup needs an exact or migratable definition, and a
running owned cleanup keeps the host active.

Without a host wake callback, an enabled, idle scheduler arms one foreground
timer for the earliest future deadline. Its callback requests a reservation
pass, which reads the stored deadline against the current clock. An early fire
after clock rollback re-arms the remaining delay. Pause and close disarm the
timer, and a replaced handle cannot wake its successor. A new owner that opens
early preserves the continuation and deadline. At or after the deadline,
resume reserves the continuation directly. A marked ordinary sleeper enters
abort cleanup as soon as its ownership constraints allow.

A phase uses `await runtime.sleep_until(until, checkpoint)` or returns a
sleeping state from its scoped commit to save document updates with the
deadline. The deadline must be a nonnegative finite time in milliseconds.
Sleep releases the sequential slot once the handler returns. The store-local
notification in `product_wake.py` serves a separate purpose.

## Generation attempts

The pure classifier in `native/durable/generation_backoff.py` models decisions
following the restart-limit guard. Its inputs include resolved safe-integer retry settings
and, for provider errors, the error classification. A clean close resumes
the pending call. A request or poll cut off in flight consumes an attempt,
even if the replacement clock precedes the original poll time. For one-based
attempt *n*, a retry is available through `n == maxRetries`. Its deadline is
the clock at the charge plus `min(baseDelayMs * 2^(n-1), maxAgentDelayMs)`.
Pi substitutes its largest safe integer for an unsafe delay before applying the cap.
A cut-off poll retains the handle. A retryable provider error starts a new
request. Overflow stays available to the compaction policy.

The `retry` reference program gates real Pi requests and polls against a faux
provider on SQLite. It records the live retry time and both stored deadlines,
a clean-close resend, two interrupted requests exhausting one retry, and one
request with two polls of the same handle. The fixture stops requests before
a partial is emitted. **U04 remains open on the native provider path.** Native generation currently
executes a completed request and buffers stream deltas in memory. An
interrupted request below the restart limit can be resent on reopen. The next
slice must persist the charge, absolute deadline, partial and next action in
one commit, bind a deferred response to its original provider for poll/cancel,
and enforce the retry and restart limits. Reopen during backoff, abort during
sleep/poll, exhaustion and clean-close resend require execution tests on both
backends before accepting U04.
