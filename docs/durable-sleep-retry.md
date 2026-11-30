# DE17 sleep and retry preparation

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
Pi 1.5.0 at `f9a26365`. The JSON fixture is the captured Pi output. The Python
timer is test support for later scheduler integration.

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
