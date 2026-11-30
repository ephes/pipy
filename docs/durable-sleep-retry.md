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
