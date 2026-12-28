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
Pi 1.12.0 at `145f6b3a`. The JSON fixture is the captured Pi output. The native phase host accepts a millisecond clock and a foreground timer
factory. A phase reads `runtime.now()` and arms a one-shot callback with
`runtime.set_timer(callback, delay_ms)`. The returned function disarms it
on the phase loop. Host delivery may arrive from another thread. Abort, close
and invocation retirement fence a previously queued callback. A host that
throws or declines falls back to the phase loop timer and reports the first
such failure through the Session reporter. As in Pi's `setTimer`, which
admits any invocation that has not ended, owned cleanup started by
`runtime.abort_owned()` can arm timers too. Its timers stop when that
invocation retires or close signals it.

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
alarm fires early, the task keeps its checkpoint and deadline. The native
scheduler then offers the outstanding deadline again so the host can arm a
replacement: after the pass, or, when the pass runs a parallel round's calls
(a round lane, DE25e), already as the lane starts and again after each
`resume()` that arrives while the lane still drives its calls, so the host
need not wait for the round to end before it re-arms. A lane whose calls go
on in their owned slots after a call parked (DE31j) no longer drives them:
a `resume()` that arrives then is answered after the pass. Pi 1.5.0 also leaves the task asleep
on early or repeated resumes. Its `harness-sleep.test.ts` expects consecutive `onWake` values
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

A parent waiting on a sleeping child, or completing and holding its outcome
over one, does not make the host active. The wake carries only the child's
deadline, also after a reopen before it. A sleeper's abort runs its handler
at once, and a fresh pending task without a registered definition (unmarked,
with no restarts) does not count as active.
[Pi comparison on SQLite](specs/2026-10-19-durable-execution-evidence.md#sleep-wake-over-parked-owners)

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
A sleep can also end with a [signal](durable-task-runtime.md#signals-and-waits-for-any-task-pi-16),
with or without a deadline; one without adds no `at` to the host wake.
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
request with two polls of the same handle. The native tests execute the same cases against Memory and SQLite and compare
external effect counts, outcomes, handle identity, attempt numbers and deadlines
with the Pi fixtures. For the poll-clock case, both owners start a poll at 1010,
recover at 1000, and cancel the original handle with retries disabled.
The generation task records the failure reason. DE18/19 own submission and run
settlement, including the corresponding unanswered input.

### Native provider settings and recovery

Pass `retry=GenerationRetry(enabled, max_retries, base_delay_ms, max_agent_delay_ms)`
to `define_generation` or `DurableProviderProfile`. Defaults are three retries,
2000 ms base delay and a 60,000 ms cap. The current host supplies the policy at
charge time. Once charged, a retry sleeps until its committed absolute deadline
even after another reopen or a change to the host policy. The frozen request,
construction target and pricing remain authoritative for subsequent dispatch.
Each normal transport call receives one logical attempt allowance; an
adapter's bounded transport fallback stays inside it (Codex: at most three
adapter transport starts). The native
error classifier excludes billing failures and context overflow from reissue.
Its patterns are pi-ai's at release 1.12.0 (`retry.ts`, `overflow.ts`; B10 in the
[1.12 bridge](specs/2026-12-28-durable-release-1.12-bridge.md); U61 had added
Zhipu's usage-limit code `1308` and LiteLLM's
`ContextWindowExceededError`). pipy's error messages never carry the
provider's prose, so the HTTP adapter runs the overflow, provider-limit and
retry patterns over the status and the whole raw error body where it reads
them and keeps only the label `provider_error_class` in the result's
metadata (DE45c-R2): `context_overflow`, `usage_limit`, or `transient` for
a retryable body behind a status Pi would not retry by itself (a 400 saying
"model is at capacity"). The label decides when present (a 413 whose body
says "rate limit" is no overflow, as in Pi); without one, a structured HTTP
status 413 (Codex and Bedrock build their own errors) counts as overflow
like Pi's `413` message pattern. The one pattern with an unbounded gap
(`input token count.*exceeds the maximum`) is two literal scans per line,
so a long body costs linear time and no backtracking state.

Provider retries inside one attempt (DE45c-R5): when preparation commits,
the request's prepared provider settings freeze the host's
`stream.maxRetries` and `stream.maxRetryDelayMs` (Pi `settings.stream`,
frozen in the `request` checkpoint) as `stream` (`max_retries`,
`max_retry_delay_ms`; present only when set, so earlier checkpoints read
as none). A value that is not a count (a non-negative safe integer) or a
delay (a non-negative safe integer or finite float) the checkpoint can
store is not frozen and keeps its default: no retries, a 60-second limit. For the families whose pi-ai
adapter wraps its request in `retryProviderRequest` (OpenAI completions,
Cloudflare Workers AI chat, Responses, Azure, Anthropic, Google, Vertex),
the durable transport sends a failed request again, up to `max_retries`
times, when it failed with status 408, 409, 429 or 5xx, or without a status
as a network failure (`retryable`), before the response opened: a
failure after the headers arrived (`provider_response_opened`, or a
Responses event received) is Pi's broken stream, which pi-ai does not send
again, and neither does native. It waits
`min(0.5 * 2^i, 8)` seconds less up to a quarter of jitter, or a wait the
adapter reports when it is within the limit (`0`: no limit; above it the
failure stands). An abort during the wait, or one that lands as it ends,
ends the attempt with the last failure. These calls are not stored: the attempt that fails after them is
one stored error, so a request that always fails is sent
`(1 + stream.maxRetries) * (1 + retry.maxRetries)` times, as in Pi. The
compaction task's summarizer request does the same with the settings it
reads. Pi's faux cases freeze the options with the request and read them
again at the next preparation; native freezes them for the whole
generation, because a stored retry resends the frozen request.

Limits (declared): Codex keeps one call per attempt (pi-ai's Codex adapter
has its own retry loop and classifier); the native adapters keep no
`retry-after`, `retry-after-ms` or `x-should-retry` header, so the waits
follow the exponential schedule; a host `DeferredProvider` owns its own
transport. Mistral, Bedrock and the faux provider take no `maxRetries` in
pi-ai either. The ordinary durable print, JSON and TUI routes set no
`stream` options: they map `retry.provider.maxRetries` (Pi's provider/SDK
retries) over `retry.maxRetries` onto the generation's retries, so the
transport sees `1 + retries` calls, each with its stored error entry;
`tests/durable/test_de45c_r2_classifiers.py` counts them at the wire on
Memory, SQLite and reopened SQLite, and
`tests/durable/test_de45c_r5_inner_retries.py` the inner retries.

A running request or poll recovered with a restart count consumes its stored
one-based attempt. A single Session commit converts any stored text and thinking
blocks to an aborted assistant entry, records its usage, and writes the retry
checkpoint and sleeping deadline or the terminal failure. A retryable provider
error retains the completed error assistant and its usage in the same commit.
A due retry advances the attempt once. The restart limit also bounds recovery
that dies while charging. At the limit the driver tries to salvage the partial
and cancel the deferred job. Past the limit it ends immediately.

Only a running request or poll is charged. Host death while a generation
sleeps in a retry or waits for its tool round leaves its record without a
restart count, as in Pi.
[Pi comparison](specs/2026-10-19-durable-execution-evidence.md#host-death-outside-a-request)

A healthy close puts an in-flight call back to pending. A replacement owner
preserves the partial before resending a request, or polls the outstanding
handle when due. Streamed assistant text and thinking deltas are recorded by the provider
thread and committed by DE26's throttled partial writer
([generation partials](durable-deferred-progress.md#generation-partials)).
Recovery converts only the stored partial. A clean close stores the changes
the Session already holds; deltas the throttle has not yet handed to a commit
are not stored.

A host with a deferred provider supplies a `DeferredProvider` as `deferred=`.
Its stable `binding` identifies the remote job namespace. `start` and `poll`
receive the provider reconstructed from the saved model, target and auth
binding, the frozen outgoing request, and the invocation's cancellation signal.
They return a completed provider result or `DeferredResponse(handle, poll_after_ms)`.
The initial default poll delay is 5000 ms. After a deferred poll, the next poll
deadline advances by at least 1 ms relative to its previous poll time.
A missing or incompatible binding refuses dispatch: when the host reaches
the poll dispatch of a saved poll (for example after a clean close) without
its binding, the task faults without polling, cancelling or a synchronous
resend. Built-in synchronous
providers continue to use their existing completion port.

A standalone request, sleeping retry or deferred poll accepts the scheduler's
leaf abort. Provider phase, kind and root-leaf eligibility are validated on the
Session line in the mark transaction. Its committed row is the authority for a
refusal too. If a replacement row invalidates an index-based route while the
mark waits, abort retries admission against the new row. Cancellation of a
running call joins its invocation. A stored
remote job is cancelled on abort, exhausted interruption or salvageable restart
limit. Cancellation is best effort and must tolerate repetition if the owner
dies before the terminal commit. A job returned after a mark or healthy close
is cancelled if its handle could not be adopted. A process killed between
provider acceptance and the first durable handle has no identifier to recover.

`test_de17_generation_sigkill.py` kills separate SQLite owners in a real
request or poll and on both sides of the subsequent charge COMMIT. Before
COMMIT the replacement clock determines the deadline. After COMMIT the saved
deadline and aborted entry survive together. The final host issues one retry
or polls the same job, with no second conversion of the partial.

A stored answer records the thinking level its request asked for
(`thinking_level`, Pi's `thinkingLevel`), streamed or polled, also after a
reopen; the level the adapter reports it used stays in
`provider_thinking_level`, which replay reads (bridge U50). Only an answer
built from a provider result records it: an answer whose host asked for no
level, or the aborted partial of a cut or a cancelled provider, records
none. A receipt written before the field settles with the level added when
it holds a provider result, and without one otherwise.
[Decision](specs/2026-11-30-durable-de16-remainder-slices.md#de17-acceptance-2026-12-09)

Every DE17 criterion holds on the DE16k–n scheduler (U50 since
2026-12-10); formal acceptance also shares DE16/P10's integrated gate.
[Acceptance table](specs/2026-11-30-durable-de16-remainder-slices.md#de17-acceptance-2026-12-09)
