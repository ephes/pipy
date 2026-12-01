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
The Python projection covers registered, unmarked leaves. Adoption and timer
reservation on the native scheduler are later DE17 work. The store-local
notification in `product_wake.py` serves a separate purpose.

## Generation attempts

The pure classifier in `native/durable/generation_backoff.py` runs after the
restart-limit guard. Its inputs include resolved safe-integer retry settings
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
a partial is emitted. Applying these decisions to native commits, preserving
partials, integrating the provider's retry/overflow classification and dispatching
or cancelling provider work remain DE17 integration.
