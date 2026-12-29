# Contributing to pipy

This repository uses a small, trunk-based contribution workflow. Read
[`AGENTS.md`](AGENTS.md) before starting; it is the authoritative repository
process policy. Product architecture is documented in
[`docs/architecture.md`](docs/architecture.md), with broader runtime and privacy
invariants in [`docs/harness-spec.md`](docs/harness-spec.md).

## Set up a clean checkout

You need Git, Python 3.11–3.15, [`uv`](https://docs.astral.sh/uv/), and
[`just`](https://just.systems/). From the root of a clean checkout, install the
locked project and development environment, then inspect the available recipes:

```sh
uv sync --python 3.15
just --list
```

`uv sync` installs the development tools declared in `pyproject.toml`, including
Pytest, Ruff, Mypy, and Zensical. Run all commands below from the repository
root. GitHub Actions workflows are manual-only; pushes do not run checks.
Local `just check` and `just test-full` are the gates. The manual workflow
offers full suites on Python 3.11, 3.14, and 3.15, Linux/macOS real-PTY jobs,
and Linux codemode probes; it is supplementary to local verification.

To check a second interpreter without replacing the normal `.venv`:

```sh
UV_PROJECT_ENVIRONMENT=.venv-py315 UV_PYTHON=3.15 uv sync --frozen --all-extras
UV_PROJECT_ENVIRONMENT=.venv-py315 UV_PYTHON=3.15 just check
```

The host version does not change codemode's pinned CPython 3.14.7 WASI guest.

## Work directly on `main`

Pipy uses trunk-based development. Make routine changes directly on `main` in
small, coherent, reviewable increments, and keep every commit green. Do not
create routine feature, topic, or other side branches. If a clean worktree is
on another branch, return to `main` before editing; if that branch already holds
completed work, merge it back promptly, validate `main`, and continue there.

Keep a slice bounded. Do not combine an architecture change with unrelated
cleanup, and update documentation in the same change whenever behavior,
workflow, or user-facing usage changes. Update release notes when they apply;
do not invent a release or publication process.

## Preserve the architecture boundaries

Use the ownership map and dependency directions in
[`docs/architecture.md`](docs/architecture.md); do not reproduce them in a new
module or document. They are executable contracts, not naming conventions.
Before adding or moving an import, inspect and run the relevant gates, especially
`tests/test_architecture_import_boundaries.py`, the focused
`tests/test_architecture_agent_*_boundaries.py` modules, and
`tests/test_architecture_archive_sdk_contracts.py`. The gates cover static
imports, selected recursive/fresh-process dependency closures, exact direct
dependencies, and the separation between the two session stores.

## Develop with focused tests

Run the smallest existing test modules that exercise the code you are changing,
then widen coverage as the slice stabilizes. For example, an import-boundary
change should start with:

```sh
uv run pytest tests/test_architecture_import_boundaries.py
uv run pytest tests/test_architecture_agent_loop_boundaries.py \
  tests/test_architecture_agent_runtime_ports_boundaries.py
```

Add focused characterization when an ownership, precedence, failure-order, or
privacy invariant is not already executable. Do not weaken an architecture,
trust, path, privacy, lint, or type gate merely to make a change pass.

Tests isolate `HOME` to avoid reading or changing developer resources. The legacy
score test runs its real probes with the already installed test interpreter:

```sh
PIPY_PARITY_PYTHON="$PWD/.venv/bin/python" bash scripts/parity_score.sh
```

This explicit mode never invokes `uv`, resolves an environment, or installs
Python. It checks the selected virtual-environment interpreter, Pytest, and both
installed console scripts before scoring any row; invalid configuration fails
immediately. The test also traps accidental `uv` calls and verifies interpreter
links and `pyvenv.cfg` stay unchanged. Keep home isolation in place rather than
restoring the real `HOME` to run nested checks. Ordinary `just parity-score`
without this variable retains its existing `uv run` dispatch.

## Test tiers

The suite has more than 21,000 tests, so `just test` does not run all of them.
Pick the tier that matches the change:

| Recipe | Runs |
| --- | --- |
| `just test` (inside `just check`) | the default gate: a small smoke set plus the tests your change affects |
| `just test-durable` | area gate: `tests/durable/` plus test files elsewhere that mention durable |
| `just test-core` | area gate: every test file outside `tests/durable/` |
| `just test-full` | every test; use it before durable deliveries |
| `just gate` | integration gate: lint, format check and Mypy once, then every test once |

All recipes pass extra arguments to Pytest (`just test-full -m "not pty"`,
`just test-durable -k sqlite`). The tiers choose test *files* before collection
in `tests/pytest_plugins/pipy_test_tiers.py`, so unselected modules are never
imported; combine `--pipy-tier` with `-k`/`-m`, not with path arguments.

Tier runs are parallel with bounded workers (pytest-xdist, `--dist=loadfile`,
so a file's module fixtures are set up once): `just test-full`,
`just test-durable`, `just test-core` and an escalated or large default gate
use half the available CPUs as workers, at least 4 and at most 8 (never more
than the CPUs): 8 on a 16-CPU machine, 4 on a 4-CPU machine. Most of the time
goes to the durable area, whose workers keep a CPU about 80 % busy, so half the
CPUs leaves room for other work on a shared machine. On a 16-CPU Mac with
Python 3.15.2, eight workers and other agents' work running alongside
(2026-11-16), `just test-full` took 422–439 s; four workers took about 720 s
in an earlier profile. `--dist=worksteal` was tried and rejected: it balanced
workers better in a sandbox but took 464–473 s against 422–439 s for
`loadfile` on the same shared machine, probably because it repeats module
fixtures on several workers. Collection resolves each test path once per file; Scheduler
tests witness actual admission/retirement events instead of waiting five
seconds on conditions that do not notify; JSON mutant cases reuse a
module-scoped three-backend capture with independent copies. No assertions,
crash cuts, backend cases or full-tier matrices were removed. See the
[duration profile](docs/test-gate-performance.md) for the measurements and the
remaining costs.

On CPython 3.15, a durable child starts with the native modules its entry
point uses. Storage imports defer provider re-exports, and the durable SDK
and CLI defer the interactive product session and adapters. Python 3.11–3.14
use their usual eager imports. Two six-worker macOS sandbox runs took
466 / 429 s, down from 558 / 478 s. The [six-worker profile](docs/specs/2026-11-30-test-speed.md)
ranks the slowest files and individual tests.

The four-worker follow-up measures full, durable and the branch's actual
default selection separately. For a smoke-only timing in a clean checkout,
use `just test --pipy-base=HEAD -n 4`. Check the selection header before
comparing default runs. See the [round 2 profile](docs/specs/2026-11-30-test-speed.md#round-2)
for the run conditions and case inventories.

On macOS the product flushes its store with `F_FULLFSYNC`, which empties the
drive's cache. It only matters when the machine loses power, costs about 4 ms a
call, and every process on the machine waits for the same drive. The test
process therefore uses the setting the product has on Linux: `synchronous=FULL`
with plain `fsync` (`tests/pytest_plugins/pipy_plain_fsync.py`). Child
processes keep the product's flush. Mark a test that is about the flush with
`@pytest.mark.product_flush`; `PIPY_TEST_PRODUCT_FLUSH=1` runs everything with
it. [Round 4](docs/specs/2026-11-30-test-speed.md#round-4) has the measurements.

A test must not depend on how busy the machine is:

- Wait for the event itself. A time limit only ends a hang, so make it generous.
- Do not prove "did not wait" with a short stopwatch. Patch the product's wait
  to a minute and check that the call returned.
- When a test holds a provider and stops the run, release the provider once the
  stop is recorded, not after the stop returned: a stop waits for the provider.
- Tests that need code mode share one compiled runtime:
  `link_runtime` in `tests/codemode_driver.py`.

A shell without job control starts `pytest &` with SIGINT ignored, and child
processes inherit that. `tests/pytest_plugins/pipy_signal_defaults.py` restores
SIGINT, so tests that interrupt a child also work in a background run. Ctrl-C
at the calling script then ends that run too.

A default gate with a single whole test file (besides the smoke set and single guard tests) runs in
one process; from two whole files on it runs on workers, never more workers
than selected files, because starting a worker costs only about a second (a
typical gate after a test-file change took 26 s serially and 11-15 s on
workers). The header line `workers: ...` says what was chosen
and why. `-n <N>` or `PIPY_TEST_WORKERS=<N>` overrides the choice;
`PIPY_TEST_WORKERS=0` (or `-n 0`) is the serial escape hatch, for example for
`--pdb` sessions (which run serially anyway) or to rule out an interaction
between workers. The controller computes the selection once and hands it to the
workers, so every worker collects the same files.

The default gate diffs the working tree, including untracked files, against
the merge base with `origin/main` (override with `PIPY_TEST_BASE=<ref>`) and
routes each changed path with the rules in
`tests/pytest_plugins/pipy_test_routing.py`:

- A changed test file runs itself and every test file that mentions it.
- A test helper, fixture, script, `.mts` driver, doc or config file runs every
  test file that mentions it by path, file name or module name, following
  mentions through other helpers, scripts and test modules.
- Tests that scan whole trees instead of naming files (architecture and
  ownership guards, the docs build, the parity-loop skill checks) are listed in
  `REPO_GUARDS` and run for any change inside the trees they scan. Register a
  new tree-scanning test there.
- Durable source, durable test support, and every file a durable manifest
  hash-pins (its `closure` maps and other `path: sha256` entries, including
  `CHANGELOG.md`, `docs/backlog.md`, `.github/workflows/ci.yml` and most of
  `src/`) add the whole durable area. After changing such a file run
  `just durable-repin` and commit the updated manifests with it.
- Other runtime source under `src/`, `pyproject.toml`, `uv.lock`, any
  `conftest.py`, `tests/pytest_plugins/`, a code file no test mentions, and any
  path no rule knows run the full tier.

A few expensive parametrized groups, listed in `FULL_TIER_MATRICES` in
`tests/pytest_plugins/pipy_test_routing.py`, run their full matrix only when
every test file runs (`just test-full`, a manual CI run, a default gate escalated
to full) or when the change itself selects their file (for example an edit to the test
file or to a script it uses). The area tiers and other default gates run the
representative cases listed there, chosen so that every branch of the group's
expectations still runs; the header and the summary name the groups that were
cut. Today that is
`tests/test_durable_loop_integration.py::test_real_loop_hard_crashes`, the
most expensive group in the duration profile (32 crash cuts at about 3.7 s
each, three child processes per cut; 12 run outside the full tier). A listed
case that the group no longer has fails the run, so rename the entry with the
test. Add a group only with a duration profile that shows it is expensive, and
never remove cases from the full tier this way.

The manual workflow's full-test jobs call `just test`; setting `CI=true`
still makes the default tier run every test. No workflow runs automatically on
push or pull request. Do not rely on Actions to complete a local gate.

The selection never shrinks to meet a time budget: when a change reaches too
far, the header and the end of the run print `ESCALATED to durable|full` with
the paths responsible. `just test-plan [paths...]` prints the selection and the
reasons without running tests. Pytest without `--pipy-tier` still runs
everything, and the plugin marks tests `durable`, `pty`, `node`, `subprocess`
and `smoke` for use with `-m`; a test file inherits the categories of the
helpers, scripts and test modules it uses.

The default gate does not use pytest-testmon. A pilot (pytest-testmon 2.3.0,
coverage 7.17, Pytest 9, Python 3.15, on the 33 test files that use
`pipy_session`) found it accurate for code that runs inside the pytest process:
small edits selected the right tests, comment-only edits selected none, and
unselected test files were not imported, under xdist too. It missed code that
runs only in child processes: testmon 2.3.0 does not measure subprocesses, and
282 of the 664 test files start child processes (the `pipy` CLI, PTY sessions,
Node, durable children). A missed failure is then recorded as passing in the
local testmon database, so later runs skip it too. Source changes, where testmon
would save the most, are exactly where that matters, so they keep escalating
visibly instead. Revisit this when testmon can measure child processes.

`just check` is the gate for commits to `main`. Run the local `just test-full`
before durable deliveries and whenever a change has reasons to reach beyond what the routing sees, such as code run only in child
processes that no test names.

When both are due, run `just gate` instead of `just check` followed by
`just test-full`. The full tier contains every test the default gate selects,
so the pair runs those tests twice. For durable changes the default gate
escalates to the durable area, which is most of the suite's time: in 32
integration gates on 2026-12-08 (four workers, shared 16-CPU Mac) the test
part of `just check` took 895 s on average and `just test-full` another 992 s.
`just gate` runs the same lint, format and type checks and the full tier once.

Before treating any contribution as complete, run the repository-wide gate and
build the documentation:

```sh
just check
just docs-build
git diff --check
git status --short
```

`just check` runs lint, repository-wide format checking, Mypy over `src` and
`tests`, and the default test gate (see Test tiers). Pytest loads
`tests/pytest_plugins/pipy_bytecode_guard.py` through `addopts` in
`pyproject.toml`; it keeps assertion-rewrite caching on during collection, even
when a collected module or script turns `sys.dont_write_bytecode` on or the
caller exports `PYTHONDONTWRITEBYTECODE` (as some agent harnesses do) or runs
`python -B`. Without those caches every Pytest process, each xdist worker
included, rewrites every test module again: full collection took 15 s instead
of 3 s. Test bodies and the child processes they start still see the caller's
setting. Helper scripts may still set that flag for their own child processes,
but keep the guard rather than working around it in `tests/conftest.py`, which
the durable manifests pin. Pytest also loads
`tests/pytest_plugins/pipy_tmp_numbering.py`, which keeps `tmp_path` and
`tmp_path_factory.mktemp` from listing the whole base temporary directory on
every call: Pytest's own numbering made each test slower than the one before
it (6,000 `tmp_path` tests in one process took 137 s instead of 13 s). `just docs-build` builds the Zensical site
through `scripts/docs.py build`, with strict link and anchor validation.
The docs build validates the site locally. Read the Docs uses
[`.readthedocs.yaml`](.readthedocs.yaml) to install only the locked `docs`
dependency group and build the same Zensical site on Python 3.14. This requires
neither the product package nor the optional codemode runtime. Hosted commands
use `python -m uv`, so they work even when pip's executable directory is absent
from RTD's `PATH`.

Inspect the final status and diff so code, tests, docs, and generated-artifact
expectations agree and the change contains only its intended paths.

## Documentation hosting

The Read the Docs project name is `pipy-agent` (the name `pipy` belongs to
another repository). Documentation is published at
<https://pipy-agent.readthedocs.io/en/latest/>. The owner imported the project on
2026-10-17; [build 35212674](https://app.readthedocs.org/projects/pipy-agent/builds/35212674/)
succeeded, and the homepage, MCP, and codemode guides returned HTTP 200.
Build status is available at <https://app.readthedocs.org/projects/pipy-agent/builds/>.
For reference, the one-time setup is:

1. Open <https://app.readthedocs.org/dashboard/import/> in the owner's RTD account.
2. Import `https://github.com/ephes/pipy`, using project name `pipy-agent`, branch
   `main`, and configuration file `.readthedocs.yaml`.
3. Confirm that the GitHub integration created the webhook, then trigger the
   `latest` build. Check that it succeeds before advertising the hosted URL.

Pushes to `main` rebuild `latest` through the RTD integration. The RTD `latest` version tracks
the checkout, including Unreleased changes. Old release tags without the hosting
configuration are not expected to build. Project creation/authentication belongs
to Read the Docs; no API tokens or webhook credentials belong in this repository.

To reproduce the hosted build without changing the normal `.venv`:

```sh
UV_PROJECT_ENVIRONMENT=.venv-docs uv sync --frozen --only-group docs --python 3.14
UV_PROJECT_ENVIRONMENT=.venv-docs uv run --frozen --only-group docs python scripts/docs.py build
mkdir -p _readthedocs/html
cp -a site/. _readthedocs/html/
```

The last two commands reproduce RTD's artifact handoff. `site/` and
`_readthedocs/` are generated output and remain ignored.

Always use `just docs-build` or `python scripts/docs.py build` with the docs
dependencies installed. The wrapper stages current `docs/` files, including
untracked contributions, and excludes the reserved `docs/audit/` and
`docs/parity-loop/runs/` scratch directories before reading their contents.
The exclusions live in `[tool.pipy_docs]` in `zensical.toml`; Zensical 0.0.41
does not implement MkDocs-style `exclude_docs`. Documentation symlinks are
refused so they cannot bypass this boundary. A successful build replaces the
generated `site/` directory completely, removing stale artifacts from older
builds. Failed or interrupted builds preserve the last successful output. Source scratch
files remain untouched.

`just docs-serve` uses the same filtered inputs in an isolated preview. It
mirrors document additions, edits and deletions every quarter second, restarts
Zensical from fresh generated state on deletions or configuration changes, and
stops its child process on Ctrl-C. Preview reports link warnings; Zensical's
strict mode is supported for builds only, so run `just docs-build` before shipping.
Preview output stays temporary; use `just docs-build` to publish local `site/`.
Direct `zensical build` or `zensical serve` bypasses the exclusion boundary.

### Rendered navigation checks

After changing navigation or documentation assets, inspect the built site at
both mobile and desktop widths. An optional behavioral check uses an **already
installed** Node.js, Playwright module, and Chromium executable; it installs
nothing and is separate from the Python test suite. Serve `site/` locally after
`just docs-build`, then in another terminal run:

```sh
PIPY_PLAYWRIGHT_MODULE=/path/to/playwright-core/index.mjs \
PIPY_BROWSER_EXECUTABLE=/path/to/chromium \
node scripts/docs_browser_check.mjs http://127.0.0.1:8000/ /tmp/pipy-docs-browser
```

For example, `python -m http.server 8000 --bind 127.0.0.1 --directory site`
serves the generated output. Stop the server after checking. The command tests
real drawer focus, keyboard/search/history/resize behavior and contained code
blocks at 390 and 1440 pixels, and saves screenshots plus a JSON report outside
the source tree. Inspect the diagrams and screenshots too; automated bounds
checks do not establish legibility. The normal docs build needs no browser.

## Independent review and review budget

Follow the diminishing-returns review rule in [`AGENTS.md`](AGENTS.md). There
is no fixed round cap: stop on a clean result, when further feedback is no longer
material, or when the documented churn signals apply. Fix material findings and
verify the repair; do not chase prose precision. Correctness defects in shared
mutable state are exempt from stopping rules and still block a commit. Record
unresolved findings and distinguish advisory closure from CLEAN. The parity-loop
workflow retains its mandatory different-family CLEAN gate.

## Session and workflow-data privacy

Read [`docs/session-storage.md`](docs/session-storage.md) before changing
capture, archive layout, catalog commands, automatic capture, synchronization,
or privacy policy. Keep raw coding-agent records outside Git by default, never
place secrets or transcript/tool/file bodies in metadata-first workflow fields,
and commit only intentionally promoted, summary-safe artifacts. The full-content
native product session tree and the summary-safe `pipy-session` archive have
different trust boundaries; changes must preserve both rather than copying one
store's policy onto the other.
