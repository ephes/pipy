# Python SDK and Headless Embedding

Pipy is designed to run both as a CLI/TUI application and as an embeddable
Python agent runtime. If a Python program needs an agentic workflow, it should
link pipy in-process through `pipy_harness.sdk` rather than shelling out to the
`pipy` CLI.

## Opt-in async durable session

The [opt-in headless CLI](durable-headless.md) composes this same async authority.
It is separate from the existing synchronous product API below.

`create_durable_product_session` and `open_durable_product_session` expose the
new native SQLite task runtime explicitly. Existing SDK/CLI defaults remain
unchanged. Pass a conversation-scoped `request_id` to `submit()` to recover the
original admission after a lost acknowledgement. Explicit `resume()` executes
the run. A tool-free session accepts fresh input after an ordinary answer.

```python
from pathlib import Path
from pipy_harness.sdk import (
    DurableProviderProfile,
    create_durable_product_session,
    open_durable_product_session,
)

async def run(profile: DurableProviderProfile) -> None:
    path = Path("/private/state/example.sqlite")
    workspace = Path("/workspace/project")
    async with await create_durable_product_session(
        path, workspace=workspace, profile=profile
    ) as session:
        admission = await session.submit("Read the project and explain it", request_id="read-project")
        result = await session.resume()
        print(admission.generation_task_id, result.status)

    async with await open_durable_product_session(
        path, workspace=workspace, profile=profile
    ) as session:
        handle = await session.get_submission(admission.submission_id)
        if handle is not None:
            print((await handle.status()).to_tree())
```

`DurableProviderProfile` takes an exact `NativeModelSpec` plus explicit absolute
`auth_path`, detached `env` and the existing native construction options, pricing
and optional host HTTP client. It captures values without resolving credentials;
it does not accept an arbitrary live ProviderPort. Two functions build a profile
without a `NativeModelSpec`: see
[your own tools and models](#your-own-tools-and-models). Supply supported tool
registrations through `tools`, or use the fixed native built-ins. An optional
canonical `request_template` contains configuration and advertised tools, with
empty user/history fields and no caller-selected session ID or live callback.

Open never creates/promotes/imports a missing or uninitialized store and never
dispatches. Empty created stores reopen before any input. Workspace/path and
finite provider/model/API/tool selection remain bound; SQLite's real PathOwner
refuses another owner. Database-basename symlinks/hard links retain its existing
refusal checks. Logical passive reads can maintain WAL/SHM/lock diagnostics and
normal close can checkpoint; they never migrate or write logical task records.

A nonterminal unprepared resume requires an explicit current profile. Full
private target/options/default/material binding occurs at first prepare; do not
interpret accepted seed metadata as an earlier private-target guarantee. Prepared
recovery consumes saved semantics, and target drift refuses before effect.
Terminal resume/inspection needs no profile/auth/material/provider construction.
Provider interruption before receipt can reissue a possibly paid request;
committed receipts never re-call the provider. Intact recovered unsafe tool
executes can continue with an explicit uncertain interrupted result, retaining
committed output/details/diagnostics without re-invocation. Changed catalogs
require the [closed noninvoking C1 preflight](durable-product-session.md#noninvoking-recovered-tool-resume-de13c1)
before scheduler writes; pre-intent work, an old provider request or any required
safe replay refuses. All historical blocked origins and their receipt fences
stay held; explicit new-attempt authorization retains its existing guards.

The facade is caller-loop affiliated. Cancellation detaches an API waiter while
accepted work remains owned; await `close()` or use `async with` before destroying
that loop. A fresh `submit()` starts an idle run or queues a follow-up on an
active run. Pass `when_busy="steer"` for steering or `when_busy="reject"` to
refuse an active run with `busy`. For busy-only input, use `await session.steer(text,
request_id=...)` to queue text after tools or at the final boundary, or
`await session.follow_up(text, request_id=...)` to queue at the final
boundary. Both return a `DurableAdmission` after commit. A fresh key while
idle raises `DurableProductError("idle")`. `observe_completed()` returns the
actual completed watch; callbacks receive full canonical product content and
remain caller-owned. Close stops future delivery without joining arbitrary
consumer callbacks. `inspect()` returns metadata only. Do not put completed
payloads, private frames/profile/audit or errors from external services in the
metadata-only workflow archive.

`commit(callback)` is the host commit (Pi `harness.commit`): the callback
gets a `DurableHostTransaction` and its admission, `host.` document writes and
display-only entries are stored together or not at all. A display-only
entry may also precede the first input, as in Pi; `completed().displays`
returns them at their committed place, and the model never sees them. A run
the commit starts still needs an explicit `resume()`; an input it queues on an
active run is placed and answered by the unselected `resume()` or the
compaction drive that already executes that run. Calling `resume()` after the
commit is safe in those cases: it joins a resume already executing, or runs
what the commit started. Beside an explicitly selected retry
(`resume(selection)`), which runs no boundary, the input stays queued, and a
bare `resume()` refuses `selection_required` while that retry is the newest
generation, also after it ended. A fresh input or `submit_continue()` then
starts a newer run with the queued items, which `resume()` executes:

```python
async def send(product, text: str, request_id: str):
    async def host(tx):
        outbox = await tx.document("outbox")
        admitted = await tx.submit(text, request_id=request_id)
        outbox[request_id] = admitted.submission_id
        await tx.append_entry("app.sent", {"request": request_id})
        return admitted

    admitted = await product.commit(host)
    await product.resume()
    return admitted
```

An admission must precede the commit's first table write (the entry above
comes after it); the callback must not call the same product session
(`reentrant`). See the [host commit rules](durable-product-session.md#host-commit-de43e).

`authorize_retry(task_id, nonce=...)` returns numeric source/new IDs and stays
paused. Tool retry preserves the original root. A retried generation requires
`DurableRunSelection(new_task_id, nonce)` on resume/open; the initial binding is
not overwritten, and there is no latest-row fallback. See the full
[durable product contract](durable-product-session.md) for holds, capability
refusals, actual lifetime and the explicit DE12/P16/later-slice boundaries.

`adjudicate_interrupted(task_id, nonce=...)` is the separate explicit same-attempt
[historical decision](durable-adjudication.md). Its `DurableAdjudication` contains
only `task_id` and `decision`; it neither invokes the old attempt nor implicitly
resumes. Fresh matching-profile admission and profile-free same-nonce replay have
different authority. An existing retry selector remains required for subsequent
resume of a successor root. Opaque or unverifiable historical records stay held.
`verify_blocked(task_id, nonce=...)` (DE13e) migrates a historical blocked call
whose stored receipt is supported, unchanged, to its ordinary settlement and
acknowledges `decision == "receipt"`. For an intent-less leaf with an absent or
empty receipt, pass `witness=path` with its original journal or effect record.
The SDK acknowledges `not_applied` or `applied` and the next resume settles
the original child as failed. Repeat the same nonce and export for recovery.

The factory keyword `restart_limit` captures an immutable host policy, defaulting
to five surviving-process restarts. Inspection exposes `restart_count` and
`restart_limit`; the unlimited policy reports a null limit. A task at the limit
ends instead of running again, and there is no parking or same-task reset: Pi
durable release 1.5 removed both, and bridge slice R15-2 removed `retry_task`,
`DurableTaskRetry` and the `restart_parked` field. A product opened with a higher
`restart_limit`, or `math.inf`, lets a task that has not ended run again. See
[restart limits](durable-restart-parking.md) for numeric admission, receipt
precedence and the endings.

The default request template has an empty system prompt and loads no workspace
context or files automatically, even when the fixed native built-ins are
advertised. It is a bare model/tool session, not the normal coding-session
prompt loader. Supply an explicit canonical `request_template` with the
host-authorized system prompt/context and the exact advertised tool catalog
when those are required; its user/history fields remain empty until admission.

`inspect()` is a bounded metadata page. Pass its `next` cursor back as
`inspect(cursor=page.next, limit=128)` until `next` is None; an empty page can
still have a continuation because terminal rows are filtered after storage
paging. Task-specific inspection does not accept paging. Explicit resume itself
follows every page when determining a child's committed hold. Cursors belong
to the existing same-store guarded read API, not a durable watch replay cursor.
Invalid task IDs use fixed `DurableProductError("invalid_request")` before reads.
If explicit close ends an active `resume()` inspection read, both its original
caller and any coalesced waiters receive `DurableProductError("closed")`; private inspection
exceptions do not cross that public boundary. Cancellation still leaves the
admitted operation and physical cleanup owned until they finish.

## Opt-in synchronous durable session

`create_durable_sync_session` and `open_durable_sync_session` take the same
arguments as the async factories and return a `DurableSyncSession` with
blocking `submit`, `submit_continue`, `commit`, `resume`, `authorize_retry`,
`adjudicate_interrupted`, `verify_blocked`, `submission_status`, `wait_submission`, `inspect`,
`completed` and `close`. It is the same async product session on the same
SQLite store, run on one private loop thread, so a store started with the
async SDK, `pipy durable` or `pipy durable tui` can be continued here and the
other way round, after a clean close or a killed process (also killed in a
tool call: the next mode settles that call once as an uncertain result and
repeats no effect, DE43g). One process writes a store at a time: a second
open of a store that is still open refuses. Tool results are the same
committed values in every mode; a `bash` command that `pipy durable rpc`
ran is in `completed().displays`, not in `messages`.

```python
from pathlib import Path
from pipy_harness.sdk import DurableProviderProfile, open_durable_sync_session

def continue_run(profile: DurableProviderProfile) -> None:
    with open_durable_sync_session(
        Path("/private/state/example.sqlite"),
        workspace=Path("/workspace/project"),
        profile=profile,
    ) as session:
        session.resume()  # finishes what the last process left unfinished
        session.submit("Summarize what changed", request_id="summary")
        result = session.resume()
        print(result.status, len(session.completed().messages))
```

Calls from any thread share the same session and input policies. `completed()` returns the committed view
including every commit acknowledged before the call. `close()` (or leaving
the `with` block) joins running work, releases the store and stops the loop
thread; later calls refuse `closed`. An interrupted wait (`KeyboardInterrupt`)
leaves the accepted work owned until close; an interrupt during `close()` is
raised after the work is joined. `reset`, `handoff`, `fork`, `clone`,
`tree` and `children` block on the async session's calls (DE30f,
[forks and reset](durable-forks.md#product-surface-de30f)); after a `fork`
or `clone`, `completed()` reads the fork. The blocking `steer` and `follow_up`
methods return the same admission as on the async SDK. `compact()` waits for
the manual compaction result. `abort()` (DE43c4) marks the conversation's
live work and blocks until an executing `resume()` has retired it; an idle
run ends `aborted` on the next `resume()`, like the async `abort()`
([product session](durable-product-session.md)).
`configure(...)` and `configuration()` (DE43c5) store and read the durable
configuration like the async methods
([product session](durable-product-session.md)). `abort_retry` and `inject`
raise `UnsupportedDurableCapability` (`incompatible`). [`pipy durable rpc`](durable-rpc.md)
serves the same store over the ordinary RPC framing, and
`open_durable_viewer` reads it read-only beside a live writer without the
lease ([read-only viewer](durable-viewer.md)). `commit(callback)` runs the
same async host-commit callback as the async session (below) on the loop
thread.
The synchronous `create_product_session` below is unchanged.

## Your own tools and models

An embedding program imports everything for its own tools and models from
`pipy_harness.sdk`. This program runs offline: its model asks for its tool,
answers, and a second session on the same store goes on with the conversation.

<!-- tests/durable/test_sdk_providers.py runs this block -->
```python
import asyncio
import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from pipy_harness.sdk import (
    AgentUserMessage,
    GenerationRetry,
    HarnessStatus,
    ProviderResult,
    ProviderToolCall,
    ToolDefinition,
    ToolExecutionResult,
    ToolRegistration,
    create_durable_product_session,
    custom_provider_profile,
    open_durable_product_session,
)


class Weather:
    definition = ToolDefinition(
        "weather",
        "Tells the weather in a city.",
        {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
            "additionalProperties": False,
        },
    )

    def invoke(self, request, context):
        return ToolExecutionResult(
            request.tool_request_id,
            f"sunny in {request.arguments['city']}",
            provider_correlation_id=request.provider_correlation_id,
        )


class Model:
    name, model_id, supports_tool_calls = "example", "example-1", True

    def complete(
        self, request, *, stream_sink=None, reasoning_sink=None, cancel_token=None
    ):
        started, last = datetime.now(UTC), request.messages[-1]
        text, calls = None, ()
        if isinstance(last, AgentUserMessage):
            city = json.dumps({"city": last.content.value})
            calls = (ProviderToolCall(f"call-{len(request.messages)}", "weather", city),)
        else:
            text = f"It is {last.content.value}."
        return ProviderResult(
            HarnessStatus.SUCCEEDED, self.name, self.model_id, started,
            datetime.now(UTC), final_text=text, tool_calls=calls,
        )


async def main(folder: Path) -> list[str]:
    store = folder / "conversation.sqlite"
    options = {
        "workspace": folder,
        "profile": custom_provider_profile(
            "example", "example-1", Model,
            context_window=200_000,
            retry=GenerationRetry(enabled=True, max_retries=5, base_delay_ms=1000),
        ),
        "tools": {"weather": ToolRegistration(Weather(), "example.weather", "1", replay="safe")},
    }
    async with await create_durable_product_session(store, **options) as session:
        await session.submit("Berlin", request_id="first")
        await session.resume()
    async with await open_durable_product_session(store, **options) as session:
        await session.submit("Hamburg", request_id="second")
        result = await session.resume()
    return [message.decode().content.value for message in result.completed.messages]


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        print("\n".join(asyncio.run(main(Path(folder).resolve()))))
```

**Tools.** `ToolRegistration(tool, implementation, revision, replay=...)` binds
a tool. The implementation name and the revision are stored, so give a tool that
behaves differently a new revision. `replay="safe"` lets a call that a crash cut
off run again; the default `"unsafe"` ends it as interrupted
([durable tools](durable-tools.md)).

**Your own model.** `custom_provider_profile(provider, model, factory)` returns
the `DurableProviderProfile` of a model the program provides. `factory` takes no
arguments and returns a `ProviderPort`: an object with `name`, `model_id`,
`supports_tool_calls` and `complete()`. pipy calls it for every attempt, on a
worker thread. A request that a crash cut off is sent again, and near the end of
`context_window` a request may ask for a summary. The answer is a
`ProviderResult` with the same provider and model; `HarnessStatus.FAILED` with
`error_type` and `error_message` reports a failure, `ABORTED` a cancelled
request. An exception from `complete()` ends the run without another attempt, so
return a failure instead. `GenerationRetry` says how often a request is sent
again, and after which delay, when a crash cut it off or its failure is
transient: the message reads like an overload, a rate limit, a timeout or a lost
connection, or the result carries `metadata={"retryable": True}`. A failure that
reads like a context overflow is compacted and sent again once where that is
possible. Exhausted quota or billing is never sent again, and any other failure
ends the run at once. The store keeps the two names: reopen it with a
profile of the same names. Such a model takes text only. The factory stays
registered until the process ends, so reuse a profile rather than build one for
each request. These profiles are for the durable factories;
`create_product_session` and `open_product_session` refuse them.

**A model of pipy's catalog.** `catalog_provider_profile(provider, model,
env=...)` uses the built-in catalog, the user's `models.json` and the login
`pipy` itself uses. API keys are read from `env` only, never from the process's
own environment, so an `env` without keys leaves the stored login and keys in
`models.json`. That file is found through `PIPY_CONFIG_HOME` or
`XDG_CONFIG_HOME` in `env`, else in the home directory of the running process;
the login through the process's own `PIPY_AUTH_DIR`, else its home directory.
`like="..."` names a model of the same provider whose settings serve a newer one
the catalog does not list yet; `thinking` is the thinking level (`off`,
`minimal`, `low`, `medium`, `high`, `xhigh` or `max`). An unknown model or level
raises `ValueError`.

```python
import os
from pipy_harness.sdk import catalog_provider_profile

profile = catalog_provider_profile(
    "openai-codex",
    "gpt-6.1-sol",
    env={"HOME": os.environ["HOME"]},
    thinking="low",
)
```

**Images.** `submit()` also takes a message with images, for a catalog model that
reads them: `AgentUserMessage(ProductContent("What is this?"),
(ImageContent(base64_data, "image/png"),))`.

**Tests.** A program is tested without a real model by giving its sessions a
`custom_provider_profile` whose model answers from a script, as above. No catalog
row or HTTP client is needed.

## Reading a conversation

`watch = await session.observe_completed()` gives the committed conversation as
`watch.snapshot`. `watch.start(listener)` takes an `async` function and awaits it
with the newest snapshot after a change; a slow listener does not get those in
between. `completed()` and the `completed` field of the result
of `resume()` are the same kind of snapshot. These functions read one:

<!-- tests/durable/test_sdk_reading.py runs this block -->
```python
from pipy_harness.sdk import (
    AgentAssistantMessage,
    AgentToolResultMessage,
    AgentUserMessage,
)


def history(snapshot):
    lines = []
    for entry in snapshot.messages:
        message = entry.decode()
        text = message.content.value
        if isinstance(message, AgentUserMessage):
            lines.append(("user", text))
        elif isinstance(message, AgentToolResultMessage):
            details = message.details if isinstance(message.details, dict) else None
            lines.append(("tool", text, details))
        elif isinstance(message, AgentAssistantMessage):
            if text:
                lines.append(("attempt" if entry.intermediate else "model", text))
            if message.error_message:
                lines.append(("error", message.error_message))
    return lines


def running(snapshot):
    return {
        slot.call_id: slot.progress.details.thaw()
        for slot in snapshot.tools
        if slot.progress is not None and slot.progress.details is not None
    }


def problem(result):
    if result.status == "held":
        return result.inspection.reason or "held"
    messages = result.completed.messages
    if result.inspection.outcome == "failed" and messages:
        last = messages[-1].decode()
        if isinstance(last, AgentAssistantMessage) and last.error_message:
            return last.error_message
    if result.inspection.outcome == "completed":
        return None
    return result.inspection.outcome or result.inspection.reason
```

A program may rely on the following fields. The classes that carry them and are
not in `pipy_harness.sdk` need no import.

**Messages.** `decode()` of an entry in `snapshot.messages` returns an
`AgentUserMessage`, `AgentAssistantMessage` or `AgentToolResultMessage`, a new
object on each call. The `messages` of the request that
[your own model](#your-own-tools-and-models) gets hold the same three classes.

| Field | On | Value |
| --- | --- | --- |
| `intermediate` | the entry, not the message | `True` for what the model said in an attempt that is not the run's answer: it failed and pipy sent the request again or tried to compact the conversation for it, or a crash, `close()` or an abort cut it off. `False` for every other message. |
| `content.value` | all three | The text, a `str`. It is empty for an answer that only calls tools and for one that failed before any text. In a tool result it can end with a `<harness>` block with pipy's own notes. |
| `details` | `AgentToolResultMessage` only | The JSON value the tool returned as `details`, else the last one it reported; `None` is JSON `null`. `NO_TOOL_DETAILS` if there is none, `LEGACY_TOOL_DETAILS_NONE` in old records that do not tell. For a call that never ran or ended without a result pipy can write `{"code": "..."}` itself. The providers of catalog models never send it. |
| `error_message` | `AgentAssistantMessage` only | Why the model's answer failed, a `str`; `None` for an answer that did not, and for one that was cut off (`intermediate`). |

**Progress of tools.** `context.report_details(value)`, on the context a tool's
`invoke(request, context)` gets, replaces the details of the running call and
returns once they are stored. The value is plain JSON: `dict` with `str` keys,
`list`, `str`, `bool`, `None` and numbers a double holds exactly;
`NO_TOOL_DETAILS` clears it. All that is stored of a running call, its output
included, has to fit 512 KiB of JSON with non-ASCII characters escaped, and
32,768 values and keys. Any other value raises `ValueError`, and
the call then ends as failed even if the tool catches that. After the call was
aborted it raises `RuntimeError`.

`snapshot.tools` is a tuple with one slot for each call of the tool round that
is open, in the order of the calls, and empty otherwise:

| Field of a slot | Value |
| --- | --- |
| `call_id`, `name` | The model's ID of the call and the tool's name. |
| `status` | `"pending"`, `"running"`, `"sleeping"`, `"waiting"` (for calls it made itself) or `"done"`. |
| `entry_id` | The `entry_id` of the result among `snapshot.messages`, once there is one, else `None`. A result appears there only after those of all earlier calls of the round. |
| `progress` | `None` before the call starts and once it is done. |
| `progress.details` | `None` if the call reported none; otherwise `progress.details.thaw()` returns a new copy of the value, which can itself be `None`. |

**Runs that did not complete.** `resume()` returns a result whose `status` is
`"terminal"` or `"held"`. Its `inspection` says more:

| `inspection.outcome` | Meaning |
| --- | --- |
| `"completed"` | The run came to its end. A queued reset can still have left an input without an answer; the status of its submission tells. |
| `"failed"` | The model failed, and the last message is an `AgentAssistantMessage` with the `error_message`. Or the request could not be sent or was cut off too often; then that message is missing or tells of an earlier attempt. |
| `"aborted"` | The run was aborted. An answer it cut off is `intermediate`, or missing if nothing of it was stored yet. |
| `"faulted"` | An exception, for example from your own model's `complete()`. The history does not hold its text. |
| `"orphaned"` | The code for the stored work is gone. |
| `None` | The run has not ended: it is held. |

The exact cause of a run that left its input without an answer is on the
submission: `(await session.submission_status(submission_id)).to_tree()` has the
`status` `"unanswered"`, a `reason` such as `"model_error"` or `"interrupted"`
and mostly a `detail` with the text.

`inspection.reason` does not explain a failure. It is `None` for a run that
ended, and for a held run it says what holds it:

- `"definition_missing"`, `"stored_version_newer"`,
  `"definition_version_mismatch"`, `"migration_required"`,
  `"migration_failed"`, `"unsupported_phase"`, `"unsupported_format"`,
  `"unsupported_graph"` or `"incompatible"`: this pipy cannot go on with the
  stored work. `"incompatible"` with the outcome `None` can also stand on a run
  that ended, when its records contradict each other.
- `"uncertain"`, `"invalid_result"`, `"receipt_held_needs_repair"` or
  `"retained_terminate"`: stored work waits for a decision
  ([adjudication](durable-adjudication.md)).
- `"abort_requested"`: an abort is under way.
- `None`: one of the run's tool calls is held; `await session.inspect()` lists
  it with its own reason.

A `resume()` that cannot start raises `DurableProductError` instead, for example
with the `code` `"no_input"` before the conversation's first input. Later, with
nothing new to do, it returns the last run's result again, with the same
`task_id`.

## Normal tool result values

Both native normal result paths preserve [tool details](tool-details.md) as
finite local JSON with explicit missing/null presence. The public presence
constants are `NO_TOOL_DETAILS`, `LEGACY_TOOL_DETAILS_NONE` and
`UNCHANGED_TOOL_DETAILS`; nested scalar/array/null composites use the finite
`NestedCallEvidence` field instead of overwriting their details. New rich
canonical histories choose v2, while saved v1 data remains byte-identical.
These normal-value changes do not activate unsafe continuation or a new
runtime/observer authority. Opt-in durable tool contexts separately support
[retained reporting](durable-tools.md#retained-reporting-and-ordinary-tool-failures-de13b)
through `report_details` (committed-prefix ACK) and `report_diagnostic` (void,
no ACK). A shared/non-durable executor never substitutes a
partial result's details for an absent final value.

Ordinary SDK results retain Python's native JSON values, including tuple
descendants normalized to arrays and integers outside exact binary64, within
the running interpreter's stdlib JSON encoding support. New ToolPort results
apply an encoding predicate separately from iterative value ownership.
Extension final/partial forwarding and replacement hooks instead retain their
stdlib JSON text roundtrip, including surrogate-pair normalization in keys and
values. That boundary requires both encoding and decoding support. Unsupported
producer values are refused before forwarding; see [failure behavior](tool-details.md).
Iterative snapshots and canonical decoding keep old deeply nested message data
and exact string representations. New durable ToolPort results share producer
admission and additionally pass the strict canonical boundary, which refuses
nonexact binary64 integers before result commit rather than rounding them.

## Synchronous product session API

Since DE44h both factories create and open durable sessions by default
(`PIPY_DURABLE_DEFAULT` unset): `provider` is then a `DurableProviderProfile`
and a live `ProviderPort` refuses `provider` before anything is written
([durable policy](#ordinary-sdk-under-the-durable-policy-de44c)). The live
`ProviderPort` lifetime this section describes is the legacy executor's, which
`PIPY_DURABLE_DEFAULT=0` selects for new sessions (the rollback; the offline
examples set it):

```python
import os

os.environ["PIPY_DURABLE_DEFAULT"] = "0"  # read once per factory call
```

`create_product_session(...)` starts one synchronous native coding lifetime with
an explicitly supplied tool-capable `ProviderPort`. `submit()` accepts nonempty
text, preserves multiline content, and returns a `CodingSessionResultSnapshot`
after all extension continuations settle. It retains the same conversation and
resources for later submissions.

`submit()` handles its text as Pi's SDK `session.prompt()` does, and as pipy's
automation modes handle a prompt ([Commands in a prompt](automation-rpc.md#commands-in-a-prompt)):
a text that starts with `/` and names an extension command (`/mcp` while the
session has MCP) runs that command and starts no run; otherwise the `input`
hooks see the text and may change or handle it; then `/skill:<name>` and a
prompt template or custom command are expanded. Everything else, the built-in
commands of the interactive session (`/exit`, `/model`, ...) and a leading `!`
included, reaches the model as text. A command's failure is reported as
`Extension "command:<name>" error: <message>` to the `diagnostic_sink`, and
its notices go there too.

See the executable, offline
[`product_session_embedding.py`](examples/product_session_embedding.py) example
for two literal submissions in one context-managed lifetime, detached immutable
idle snapshots, and an explicit tool-capable fake. Production callers construct
and inject a real provider through pipy's provider boundary.

`open_product_session(...)` starts a fresh lifetime over one exact existing
native session-tree JSONL file. It requires the same explicit provider and a
workspace that matches the stored, absolute header cwd after resolution. It is
for deliberate reopen after the prior public lifetime has closed; it does not
replace a live facade or select a recent/session-id target.

```python
from pathlib import Path

from pipy_harness.sdk import ProviderPort, create_product_session


def work(provider: ProviderPort) -> None:
    with create_product_session(workspace=Path.cwd(), provider=provider) as session:
        session.submit("Create a small example and check it")
        result = session.submit("Read the example and explain the check result")
        print(result.user_turn_count)
```

Construct the real provider through pipy's existing provider-construction
boundary, then inject it. The factory does not choose a catalog provider or a
fake implicitly. Tests can explicitly inject a tool-capable fake.

All factory arguments are keyword-only:

| Argument | Meaning |
| --- | --- |
| `workspace: Path` | Required directory; expanded, resolved and validated before preparation. |
| `provider: ProviderPort` | Required tool-capable provider; a `DurableProviderProfile` for a [durable session](#ordinary-sdk-under-the-durable-policy-de44c). |
| `tools` | Optional name-to-model-tool dictionary; defaults to the production registry. A [durable session](#ordinary-sdk-under-the-durable-policy-de44c) takes `{}` only. |
| `settings: SettingsManager` | Optional existing settings/trust owner; omitted settings fail closed for project sources. |
| `resources: RuntimeResourceOptions` | Optional native resource loading options, including explicit extensions. |
| `tree: NativeSessionTree` | Optional private product tree (legacy writer); otherwise ephemeral (on Memory under the durable policy, the default). |
| `observer: AgentEventSink` | Optional fixed canonical sink implementing `emit(event)`; receives full-content `AgentEvent` values. |
| `diagnostic_sink: Callable[[str], None]` | Optional synchronous diagnostic destination. |
| `load_context_files: bool = True` | Discover workspace instructions normally; `False` matches `--no-context-files`. |
| `codemode: CodemodeOptions` | Optional; gives the session the `codemode` tool. See [Codemode, tool search and MCP](#codemode-tool-search-and-mcp). |
| `tool_search: bool = False` | Gives the session the `tool_search` tool. |
| `mcp: McpOptions` | Optional; gives the session MCP servers. |

`ProductSession`, `CodingSessionResultSnapshot`, `AgentEvent`, `AgentEventSink`,
`CodemodeOptions` and `McpOptions`
are exported alongside both product-session factories from `pipy_harness.sdk`. There is no workflow
archive or caller-owned stream requirement. Mutable injected settings, private
trees and other resources retain their native ownership requirements; do not
share them across simultaneously active lifetimes. In particular,
`SettingsManager.bind_state_lock` runs during composition, before workers can
reach settings; it is not a live rebinding facility.

To reopen a durable tree, pass its path explicitly. The loader is strict at this
public boundary: malformed JSON, unrecognized or invalid entries, duplicate
headers/entry IDs, and invalid parent or anchored-compaction ancestry refuse
before provider work, extension activation, or append. Existing internal and
CLI tree opens retain their permissive recovery behavior. Pipy holds one
process-local lease for each canonical durable path across both
`open_product_session(...)` and `create_product_session(..., tree=tree)`;
relative and symlink aliases conflict while a public lifetime is active. The
lease releases on startup failure and on normal, terminal, or explicit close.
This is not a cross-process file lock.

```python
from pipy_harness.sdk import open_product_session

with open_product_session(
    workspace=Path.cwd(), session_path=session_file, provider=provider
) as session:
    session.submit("Continue from the durable conversation")
```

### Ordinary SDK under the durable policy (DE44c)

Both factories read `PIPY_DURABLE_DEFAULT` once and select their session
with the [ordinary selector](durable-session-selection.md); a value other
than `0` or `1` refuses before any file is opened. Under the durable policy
(`1`, or the variable unset since DE44h),
`create_product_session` without `tree` runs an ephemeral durable product
on Memory: no session file, state for the life of the process. Pass a
`DurableProviderProfile` as `provider` (a live `ProviderPort` cannot be
reconstructed after a restart). Omitted `tools` binds the seven built-in
tools (`read`, `bash`, `edit`, `write`, `grep`, `find`, `ls`), a mapping of
`ToolRegistration` values binds those, and `tools={}` none. Since DE44l
the session also binds the tools of the global extensions (as the
ordinary SDK without `settings` activates them; `resources` with extension
options such as `RuntimeResourceOptions(no_extensions=True)` or
`extension_paths` applies) and, with `mcp=McpOptions(...)`, of the
configured MCP servers
([the ordinary tool catalog](durable-tools.md#the-ordinary-tool-catalog-de44l)).
A session the ordinary SDK creates keeps the ordinary loop's stops, stored with the
session so every reopen counts the same way: 50 tool invocations per run
(a call past it gets the error result `tool budget exhausted (limit 50)`)
and a run that fails on the third malformed call in a row
([ordinary tool stops](durable-tools.md#ordinary-tool-stops-de44i); Pi
durable has neither). The profile's request
material is kept in its auth store (`<auth_path>.request-material`), as for
every durable session. `open_product_session` opens an exact
durable SQLite store, or a migrated tree whose route selects one, durably
under either value; a native tree and an injected `tree` keep the legacy
writer. A migrated session's imported coding history leads
`snapshot().messages` and every `submit` result, as an ordinary reopen holds
the tree's history (DE44j); usage and the counters count the durable rows
only. [Imported history](durable-legacy-migration.md#imported-history-on-every-view)

```python
from pathlib import Path

from pipy_harness.sdk import (
    DurableProviderProfile,
    create_product_session,
    open_product_session,
)


def work(profile: DurableProviderProfile, store: Path) -> None:
    # The default (PIPY_DURABLE_DEFAULT unset): an ephemeral durable session.
    with create_product_session(workspace=Path.cwd(), provider=profile) as session:
        first = session.submit("Read the project and explain it")
        print(first.messages[-1])
    # Reopen a store an ordinary start created (pipy -p, the editor, RPC).
    with open_product_session(
        workspace=Path.cwd(), session_path=store, provider=profile
    ) as session:
        session.submit("Continue where we stopped")
```

Roll back with `PIPY_DURABLE_DEFAULT=0`: new sessions use the live
`ProviderPort` lifetime above, and an existing store still opens durably.
A live `ProviderPort` under the default refuses
`DurableOrdinaryUnsupported` with `capability == "provider"` and names that
value as the next action.

The session keeps the ordinary contract: `submit` returns a
`CodingSessionResultSnapshot` after the submission settles, snapshots are
frozen dataclasses whose `messages` tuple may share message objects with
other results (as
the ordinary facade shares its history; a migrated session's imported
prefix is the same objects in every result, so treat tool `details` as
read-only), `cancel` works from any thread, the observer receives each
committed fact's `AgentEvent` values once (history committed before the
open is not replayed, except a run an earlier lifetime left open: it is
projected again from its start, so its events stay balanced), and an error closes the lifetime
and releases the store; an error the observer raises closes it too. The
provider request carries the same system prompt, tools and messages as
the ordinary session's. To keep a durable session on disk, create the
store with `create_session_store(..., tool_stops=True)` (the ordinary
stops) or `create_durable_sync_session` (Pi's behaviour, tools only
through the durable SDK) and open it here.

What the durable product cannot bind yet raises
`DurableOrdinaryUnsupported` (a `ValueError` with `capability` and the next
action) before any provider call or effect: a live `ProviderPort`, `tools`
given as plain tool ports (they carry no recovery identity),
`tool_search=True`, an extension that registers `before_agent_start`
hooks beside listed MCP servers or with a model that takes
mid-conversation system messages, or `mcp_servers_change` hooks beside
the built-in MCP (`extension_hooks`, [DE44zc](durable-hooks.md#before_agent_start-and-mcp_servers_change-de44zc);
`before_provider_request` and `before_provider_headers` run since
[DE44ze](durable-hooks.md#provider-request-and-header-hooks-de44ze)), a profile of a built-in
row whose provider an activated extension registers, or of a model that
provider does not list (`extension_providers`, DE44za). A text naming
`/mcp` runs the ordinary `/mcp` and its changing forms, its notices to the
`diagnostic_sink`, nothing admitted; a changed server's tools are taken
at the next run (DE44zh, [`/mcp`](durable-hooks.md#mcp-de44za)). A profile of the extension's row
(`DurableProviderProfile(NativeModelSpec(provider, model, model,
"extension-provider"), auth_path=..., env=...)`, no key, client or
`models.json` auth) runs on the extension's provider (DE44zd,
[extension providers](durable-hooks.md#extension-providers-de44zd)); the explicit durable entry points refuse it
`incompatible`. An activated extension's command runs
and `submit` returns the last result unchanged, as does a text an `input`
hook handles (DE44v, [ordinary extension hooks](durable-hooks.md#ordinary-extension-hooks-and-commands-de44v)).
The lifecycle observers and the session gates run as
in the ordinary SDK; `fork`, `clone`, `new_session` and `switch_session`
ask `session_before_fork` or `session_before_switch` first (a refusal is
`extension_refusal`) (DE44z, [other events](durable-hooks.md#the-other-events-de44z)).
A text's `@path` and `@image:` references resolve as in the ordinary SDK,
from the text the `input` hooks leave
([DE44t](durable-generation.md#input-references-de44t)); a skipped
reference's line goes to `diagnostic_sink`. `settings`
and every `resources` option are the ordinary SDK's (DE44m): the session
composes the ordinary system prompt under them, a `/name` text a skill,
prompt template or custom command claims is submitted as its expansion,
opening a store (also with `load_context_files`) stores this session's
system prompt (an equal one writes nothing; a run seeded before keeps its
prompt) and keeps the store's tool budget, `images.blockImages` of the
settings is read at each request beside the profile's own image policy,
and a session transition stores the same start in its replacement.
Persistent ordinary sessions support
`fork`, `clone`, `new_session` and exact-path `switch_session` for
[these sources and targets](durable-session-selection.md#children-and-picker-edits-de44a2).
Observer events arrive once the submission settles,
not while it streams; an observer on a store whose history the projection
cannot show (a fork's inherited history) gets no events and one notice on
`diagnostic_sink`. A run that ends without an answer sets
`provider_failure`, except an aborted one. `cancel` acts while `submit`
runs (idle it is inert); a cancel while the input is being admitted aborts
right after the admission. Like Pi's abort it ends the conversation's live
work, including a recovered earlier run `submit` settles first. An input
already placed in the conversation stays there after an abort; an input
still queued behind that earlier run is withdrawn and missing from the
returned snapshot. Other `tools`, `mcp` or extension options than the
store was created with take effect at the next run boundary (DE44p; a
recovered run keeps its catalog), and a store the explicit durable SDK created with tools (it has no
ordinary stops) refuses `tools` here before any session write (no
repair, activity marker or input; SQLite may still checkpoint its log on
close); open it with the durable SDK. `~` in `session_path` is expanded. See the
[DE44c limits](specs/2026-12-09-durable-de44-slices.md).

### Codemode, tool search and MCP

The `pipy` command has [`codemode`](codemode.md),
[`tool_search`](mcp.md#tool-search) and [MCP](mcp.md) built in. A product
session has none of them until you ask: without the three arguments below it
has no `codemode` or `tool_search` tool whatever the `defaultTools` setting
says, reads no `mcp.json` and connects to no server.

```python
from pipy_harness.sdk import CodemodeOptions, McpOptions, create_product_session

with create_product_session(
    workspace=workspace,
    provider=provider,
    settings=settings,
    codemode=CodemodeOptions(),
    tool_search=True,
    mcp=McpOptions(),
) as session:
    session.submit("Count the Python files and list the three largest.")
```

`codemode=CodemodeOptions()` and `tool_search=True` register the tool without
activating it, as Pi does. A tool becomes active in one of two ways:

- The `defaultTools` setting names it. `["+codemode", "+tool_search"]` adds
  both to the default tools; a list without `+` replaces the default tools.
  The setting is read only when the session uses pipy's own tools, that is
  when you do not pass `tools`.
- MCP activates it for its servers: `codemode` for a server with `codemode`
  tools, `tool_search` for a server with `deferred` tools
  ([control tool exposure](mcp.md#control-tool-exposure)). This also works
  with your own `tools`.

`codemode` needs its runtime (`pipy codemode install`). Where the runtime is
missing, the session says so once through `diagnostic_sink` and goes on
without the tool. A session with MCP but without the tool that reaches a
server's tools gets the warning `MCP tools are only reachable from the
codemode or tool_search tool, but neither is active; they cannot be called.`

`CodemodeOptions` replaces the [`codemode` settings](settings.md) for the
session. A field left at `None` keeps the setting.

| Field | Replaces |
| --- | --- |
| `mode: "on" \| "only"` | `codemode.mode` |
| `inline_budget: float` | `codemode.inlineBudget`; a finite number that is not negative |
| `models: bool` | Default `True`. Durable code mode only: `False` gives scripts no `models` functions (the catalog, classifiers, image generation); the ordinary code mode has none. |

Under `PIPY_DURABLE_DEFAULT=1`, `codemode=CodemodeOptions(...)` installs
durable code mode where the ordinary session would activate its code mode
(the `defaultTools` setting, or MCP for a `codemode` server), with the
`models` functions from the host's catalog unless `models=False`; `mode="only"`
(or the `codemode.mode` setting `"only"`) raises
`DurableOrdinaryUnsupported` (`codemode`). See
[durable code mode in the hosts](durable-tools.md#durable-code-mode-in-the-hosts-de38c1).

`mcp=McpOptions()` gives the session MCP as the `pipy` command has it: the
servers of `mcp.json` in the config home, and of the project's `mcp.json`
when `settings` says the project is trusted (without `settings` it is not).
The servers start connecting when the session is created and are closed when
it is closed; a transition to another session closes them and starts them
again, as Pi's MCP extension does on `session_shutdown` and `session_start`. Every field of `McpOptions` replaces one part and defaults to
what the command does.

| Field | Meaning | Default |
| --- | --- | --- |
| `load_config` | `load_config(*, config_home, cwd, project_trusted)` returns the servers as a `LoadedMcpConfig`. It is called when the session is created and again by each `fork()`, `clone()`, `new_session()` and `switch_session()` that completes, which close the servers and start them again ([another session](mcp.md#reloading)). | `load_mcp_config`, which reads the `mcp.json` files |
| `create_transport` | `create_transport(entry, cwd, auth_provider)` returns the transport to one server. | stdio for a `command`, streamable HTTP for a `url` |
| `credentials` | The `McpOAuthCredentialStore` with the servers' OAuth credentials. | `mcp-auth.json` in the config home |
| `log_path` | The file server log messages are appended to. | `mcp.log` in the config home |
| `open_url` | `open_url(url)` opens the authorization URL of a sign-in. | the system's browser in a terminal session, nothing otherwise |
| `update_config` | `update_config(entry, patch)` saves a change that `/mcp` made to a server (`enabled`, `exposure`). | editing the `mcp.json` that defines or overrides the server |
| `startup_wait_seconds` | How long the first prompt waits for servers with `direct` tools that are still connecting ([waiting for servers](mcp.md#waiting-for-servers)). | 10 |

`LoadedMcpConfig` and `McpServerEntry` are in
`pipy_harness.native.mcp.config`, `McpOAuthCredentialStore` in
`pipy_harness.native.mcp.credentials`, and the transport contract with an
in-memory pair in `pipy_harness.native.mcp.transport`.

The `extensions` setting that turns MCP off for the command
(`-builtin:mcp`) does not apply to a session that passes `mcp`.
`RuntimeResourceOptions(no_mcp=True)` still turns MCP off. An extension that
registers the `/mcp` command [replaces MCP](mcp.md#replace-the-built-in-mcp-support)
in such a session as in the command.

A server whose entry has `auth.provider`
([a provider's token](mcp.md#a-providers-token)) is sent that provider's
token as in a `pipy` session, although the session's own provider is the
one you pass: from `auth.json`, the provider's API-key environment
variable, the `models.json` `apiKey` and the Codex login, in the default
files (`PIPY_AUTH_DIR`, `PIPY_CONFIG_HOME`), as Pi's SDK builds its model
runtime over the default `auth.json` and `models.json`. A provider one of
the session's extensions registers is answered as in a `pipy` session.
There is no `--api-key`. The files are read when a server first asks for a
token. As in Pi, there is no option that passes a token.

`open_url` and `update_config` serve the `/mcp` command and its sign-in:
`submit("/mcp login docs")` opens the sign-in through `open_url`. A product
session has no UI, so `/mcp` without a subcommand opens no manager view (its
status goes to the `diagnostic_sink`), and `update_config` is used only by an
`McpManager` change the embedder makes itself.

The executable, offline
[`sdk_codemode_mcp.py`](examples/sdk_codemode_mcp.py) example turns all
three on, passes its own `load_config` and a `create_transport` to a server
in the same process, and runs one prompt in which a scripted provider finds
the server's tool with `tool_search` and calls it.

Different from Pi:

- Pi's SDK adds three extension factories to a resource loader
  (`createCodemodeExtension`, `createToolSearchExtension`,
  `createMcpExtension`). In pipy the three are not extensions, so they are
  arguments of the session factories.
- Pi's `loadConfig` gets the extension context. pipy's gets the three values
  the default reads from it.
- `CodemodeOptions` has no `models` field: pipy's scripts have no model
  catalog.
- Pi's MCP extension connects on `session_start`, which an SDK caller
  triggers with `bindExtensions()`. A pipy product session starts its
  extensions and servers when it is created.
- `startup_wait_seconds`, `inline_budget` and `mode` are checked when the
  options are made; Pi takes any value.
- In Pi's SDK an MCP factory is not left out when another extension
  registers `/mcp`; that rule is for the CLI's built-in extensions. pipy
  applies it to every session with MCP.

### Operations and failures

`submit(content)`, `snapshot()`, `close()` and context entry/exit require the
construction thread and reject synchronous callback reentry. Whitespace-only or
non-string submissions refuse without retiring the session. `snapshot()` returns
the existing detached immutable native projection, including messages, usage and
provider failure and a separate `preparation_failure: AgentFailure | None`. It
remains readable after close. Both observer and diagnostic callbacks may
originate on provider or tool workers as well as the construction thread. Sinks
must tolerate those calling threads; the facade adds no callback serialization.
They may call `cancel()`, but cannot call the thread-confined operations from
workers or through reentry.

`cancel()` is the sole cross-thread method. It signals the current accepted
submission through canonical provider, semantic-summary and model-tool
cancellation. Idle cancellation is harmless, and a retired submission's delayed
cancellation cannot affect the next one. Cancellation does not undo tool effects
or guarantee that an already accepted tool will not run. A tool result that
completed before its cancellation signal remains recorded; late success after
cancellation is discarded. Uncooperative extension tools use bounded cleanup;
already entered callbacks may finish later, while the native output gates prevent
new provider deltas and tool live-output callbacks after execution retirement.
No additional driver worker or queue is created.

A returned provider failure remains visible in the snapshot and can be followed
by another submission. A request-preparation refusal also settles recoverably,
without a provider call or assistant message lifecycle events. Its full typed
failure appears in `preparation_failure` and the canonical failed run event;
accepted input, completed tools and usage remain recorded. The preparation field
clears before a new accepted input's callbacks or when context is replaced,
including an extension continuation in the same submit. Provider-failure
retention is independent. Model-aware admission now uses declared metadata or an
explicit `compaction.contextWindow` ceiling, with an estimated output reserve.
An injected provider without a resolved declaration stays unknown unless a ceiling
is supplied. Invalid policy and final estimated overflow refuse recoverably; later
settings changes apply to the next request preparation. Estimates are not
guaranteed fit.

On a persistent tree, a first-iteration cut that keeps only the newly accepted
prompt writes a compaction entry that keeps no earlier entry (Pi's
`firstKeptEntryId ?? id`); normal settlement then persists the accepted user once,
after it. Other cuts without a durable origin still refuse. See
[Compaction](compaction.md) for this boundary. Public compact/model/context
controls remain unavailable. Correct injected settings for a later submission, or
close and create a new session when explicit context replacement is needed.
Request-preparation refusals do not trigger provider retry. The separate
one-shot CLI runtime keeps its existing behavior.

Each ordinary product provider request captures the current retry settings once.
Like Pi's agent-level auto-retry, any provider may retry a failure that Pi's
classifier treats as transient (see [Retries](providers.md#retries)), also after
partial output; the prepared OpenAI-Codex capability reuses its body and headers,
and other providers are called again with the same request. Completed tools and
accepted input are not replayed. Settings changes apply to the next provider
request. Cancellation covers retry backoff and provider phases, and stale
context blocks reissue through the existing fatal cleanup. Auxiliary summaries
used by semantic compaction capture the same policy and prepared capability while
keeping deltas and usage private, while existing CodingSession automation
observers expose bounded dedicated summary retry statuses; canonical ProductSession
AgentEvent subscriptions do not gain these records. Their original cut and context
witness gate every reissue and final acceptance. Branch summaries share the
captured execution policy and dedicated status projection. D5d adopts RPC retry controls through that ordinary
canonical owner; it does not expose auxiliary-summary retry controls or change the
in-process `ProductSession` surface.

A terminal driver failure, such as three consecutive malformed tool calls,
retires the lifetime and raises `RuntimeError` containing
the native failure type and explanation. Its retained history and counters remain
available through `snapshot()`. Unexpected provider or observer exceptions propagate
through native cleanup and retire the lifetime; later submissions refuse.
Construction failure cleans up the startup candidate. Normal close and context
exit dispose once. Callers must use the context manager or close explicitly;
dropping the object provides no finalizer guarantee.

Rendered transcript presentation is discarded without buffering. Diagnostics
are delivered to `diagnostic_sink` as individual nonempty write fragments, which
may contain partial lines or standalone newlines; flush adds no fragment. The
sink follows the originating native callback's synchronous failure semantics.
Without a sink, diagnostics are dropped and structured failures remain visible
in state/results. Diagnostics and canonical events can contain private product
content and must not be routed into metadata-only workflow summaries.

## D6c staged frontend adoption and compatibility retirement

The product-session API above is the only supported in-process coding API. The
interactive, JSON, print, and RPC modes drive the same canonical coding session
and agent loop through mode-specific adapters. The installed `pipy run --agent
pipy-native` command remains a separate one-shot CLI surface: it reaches its
compatibility runtime through `PipyNativeAdapter`, and retains its metadata
archive, streaming, failure, and exit behavior.

D6c1 adds a checked-in hermetic
`create_product_session` example, executes it in a focused test, and makes that
example the README's primary Python embedding path. It injects an explicit
tool-capable fake, performs two submissions in one construction-thread lifetime,
observes detached idle snapshots, closes through the context manager, and creates
no workflow archive. It changes no runtime package, provider selection,
session-tree policy, SDK export or compatibility behavior.

Terminal session replacement remains a separate adoption program. D6c3 and
D6c5 give the terminal lifetime the D6b canonical lease slot and route resolved
`/resume` and `/new` through it. D6c7 routes terminal `/fork` and `/clone`
through the same owner. D6c8 fixed the remaining terminal `/import` contract;
D6c9 claims and publishes the staged persistent copy through that same slot and
coordinator while the adapter retains its recovery and presentation policy.
Listing, rename/delete, `/tree`, export/share, and compatibility retirement
remain outside the adopted transition slices.

### D6c10/D6c11 one-shot Python facade retirement contract

D6c10 fixes the retirement boundary and D6c11 implements it. Repository source
has no production caller of `run_native` or `make_native_run_request`; their
callers are this documentation and dedicated compatibility tests. The supported
Python embedding path is now the persistent product session demonstrated above.
Because pipy is private and has no users before parity, removal follows the
no-deprecation policy: no aliases, notices or shims remain.

After D6c11, `pipy_harness.sdk.__all__` contains exactly `AgentEvent`,
`AgentEventSink`, `CodingSessionResultSnapshot`, `ProductSession`,
`ProductSessionTarget`, `ProductSessionTransitionError`,
`ProductSessionTransitionFailure`, `ProductSessionTransitionResult`,
`ProviderPort`, `create_product_session`, and `open_product_session`. The module
deletes `run_native`, `make_native_run_request`, `DEFAULT_NATIVE_AGENT`,
`DEFAULT_NATIVE_SLUG`, and the one-shot-only re-exports `CapturePolicy`,
`HarnessRunner`, `HarnessStatus`, `RunRequest`, `RunResult`, and
`StreamChunkSink`. Generic harness callers can continue importing their owned
types from the top-level `pipy_harness` package; provider contracts retain their
native owner. The surface has grown since; `HarnessStatus` is back as the status
of a `ProviderResult` ([your own tools and models](#your-own-tools-and-models)).

The installed `pipy run --agent pipy-native` path does not import `sdk.py`. It
continues to construct `PipyNativeAdapter`, drive it through `HarnessRunner`, and
use `NativeHarnessCompatibilityRuntime`. Its one-shot metadata archive,
`RunResult`, stdout/stream privacy, provider resolution, failure and exit
behavior remain unchanged. The adapters/native packages, root harness exports,
shared models, runtime and CLI wiring are outside the D6c11 write set. D6c11 does
not give the command product-session semantics or rename its private streaming
adapter.

Acceptance uses an exact product-only SDK export/absence test, runs the hermetic
two-turn example plus product create/reopen/transition tests, and retains direct
CLI/one-shot-runtime/archive tests as unchanged witnesses. README and current
SDK, automation, parity and architecture documentation remove the Python
one-shot offer while continuing to document the separate CLI, JSON and RPC
surfaces. Historical dated evidence remains unchanged.

## D6b public session-transition contract

**D6b3 shipped:** `ProductSession.fork()`, `clone()`, `new_session()`, and
`switch_session()` and the matching JSONL RPC commands use the native
transition owner. Terminal command adoption remains deferred to D6c.

D6b adds four construction-thread, idle-only operations to the existing
`ProductSession` facade. They are not factories and do not create another
coding lifetime: `fork(entry_id: str | None = None)`, `clone()`,
`new_session()`, and `switch_session(session_path: Path)`. They use the
facade's already validated workspace and its current explicit provider,
tools, settings, resources, observer, diagnostic sink, and context-file
policy. A transition never selects a provider, adopts a target workspace, or
changes the CLI runtime semantics.

Each method returns this frozen public value (exported from
`pipy_harness.sdk` with `ProductSession`):

```python
@dataclass(frozen=True, slots=True)
class ProductSessionTarget:
    session_id: str
    session_path: Path | None
    leaf_id: str | None

@dataclass(frozen=True, slots=True)
class ProductSessionTransitionResult:
    operation: Literal["fork", "clone", "new", "switch"]
    status: Literal["completed", "refused"]
    active: ProductSessionTarget
    previous: ProductSessionTarget | None
    refusal: Literal[
        "ephemeral_source", "missing_leaf", "unknown_entry",
        "extension_refusal", "lease_conflict"
    ] | None

@dataclass(frozen=True, slots=True)
class ProductSessionTransitionFailure:
    operation: Literal["fork", "clone", "new", "switch"]
    retained: ProductSessionTarget
    stage: Literal["load", "create", "publish", "rebuild"]
    published: bool

class ProductSessionTransitionError(RuntimeError):
    failure: ProductSessionTransitionFailure
```

`completed` has `refusal is None` and exactly one active tree; except for the
same-target no-op its active target differs from `previous`. `refused` reports
the still-active old target in `active`, has `previous is None`, and has one
listed refusal. `session_path` is `None` for an ephemeral current or previous
tree, including an `ephemeral_source` refusal. A same-path
`switch_session` is a successful no-op: it reports `completed`, retains the
same target in both `active` and `previous`, runs no extension hook, changes no
lease, tree pointer, queue, context, or event/UI binding. Invalid public
argument types and empty/invalid entry identifiers raise `TypeError` or
`ValueError` before an operation begins. Unexpected loading, creation,
persistence during creation, or rebuild failures raise `ProductSessionTransitionError`; its
frozen `.failure: ProductSessionTransitionFailure` records the coordinator's
retained target and whether that target was already published. The SDK exports
`ProductSessionTarget`, `ProductSessionTransitionResult`,
`ProductSessionTransitionFailure`, and `ProductSessionTransitionError` alongside
`ProductSession` and the two factories. It deliberately does not expose
arbitrary exception text as a machine-readable outcome. Closed, reentrant
or non-idle calls retain the current `ProductSession` `RuntimeError` behavior;
they do not manufacture a transition result.

All four methods have the same thread and reentry rules as `submit()` and
`close()`: the construction thread calls while the existing facade is open and
the native queue is truly idle, with no accepted, reserved, extension-delivered,
or settling run. `cancel()` remains the only cross-thread operation. The
current provider and validated workspace remain owned by the facade for its
whole lifetime. A completed transition tells the loaded extensions as Pi's
runtime does: `session_shutdown` with `reason` `new`, `resume` or `fork` and
the new session's file as `target_session_file`, then, once the new session's
history, settings and tools are in place, `session_start` with the same
reason and the old session's file as `previous_session_file`. A refused
transition sends neither. Construction sends `session_start` with `startup`
and retirement `session_shutdown` with `quit`. A completed transition also
starts the tool selection again from the configured tools and restarts the
MCP servers of a session made with `mcp` (see
[Codemode, tool search and MCP](#codemode-tool-search-and-mcp)).

`fork(entry_id)` requires a persistent source. With no `entry_id`, it uses the
current leaf; with one, it accepts an exact existing entry ID of any native
entry type, not merely a user entry. It copies that entry's root-to-leaf branch
from the guarded active in-memory tree; it does not permissively reopen the
source path.
`clone()` is `fork()` of the current leaf and refuses `missing_leaf` for an
empty persistent source. Both retain the terminal command's child semantics:
the child gets a fresh session ID and fresh entry IDs, `parentSession` points to
the source path, labels are reattached to mapped IDs, branch-summary references
are remapped, and the source name is copied. The child directory is exactly the
source persistent file's parent; callers cannot provide a child path or
directory. A fork/clone first resolves the selected source entry, then runs the
`session_before_fork` gate with the existing `operation="fork"` vocabulary,
then creates and claims its child before it can be published. The public result
still distinguishes `fork` from `clone`.

`new_session()` is the public equivalent of terminal `/new`. It uses the
current persistent tree's parent directory and creates a fresh, empty,
persistent tree for the already-owned workspace. It refuses `ephemeral_source`
when the active facade has no persistent tree. It runs `session_before_switch`
with target `"new"` before durable creation, so a veto leaves no new file.
`switch_session(session_path)` canonicalizes its exact supplied path and first
detects a same-target no-op without reading it. For another target it calls
`session_before_switch` with that canonical path, then claims the candidate
through the D6a canonical registry, then strict-loads and workspace-validates it
while the claim is held. It does not do partial-ID lookup, recency selection, or
permissive recovery. This preserves D6a claim-before-load protection and keeps
target content unread until an extension allows the operation.

The gate is fail-closed. A hook veto or hook failure returns the one stable
`extension_refusal`; the public projection never infers a crash from a
diagnostic string. Neither starts persistence, releases the old lease,
publishes a tree, rebuilds state, or emits a successful-transition observation.
For the public API, the one successful transition observation is its returned
immutable result; besides the `session_shutdown` and `session_start` that tell
the extensions about the replacement (see above), it emits no
extension-completion event and has no UI subscription to rebind. RPC supplies one correlated result and one
event/UI rebind. D6b does not add a second extension lifecycle generation or an
event bus.

`src/pipy_harness/native/repl/session_transition.py` is D6b's narrow native
owner. D6b1 creates it, moves D6a's process-local canonical-path registry there
as `CanonicalSessionLeaseRegistry`, and adds its guarded
`CanonicalSessionLeaseSlot`. The slot holds at most one current lifetime lease;
all current-lease reads, replacement and retirement go through it. D6b1 composes one
`SessionTransitionCoordinator` in `native/repl/wiring.py`. Its typed port is
returned through the already prepared native lifetime. `product_api.py` calls
that port; native modules never import the facade or SDK. The port receives the
existing `RunControlState` tree setter, extension gate and
`CodingProductSessionCoordinator.rebuild_active_history` callbacks from wiring;
it does not own a queue, lifecycle, renderer, event bus, or DI container. The
same port serves RPC and is the eventual terminal-adoption seam.
The neutral module defines the exact immutable transition values and typed
error; `product_api.py` and `sdk.py` re-export those same classes rather than
maintaining a second public projection.

The slot prepares a candidate handoff by claiming its canonical path while
retaining the old current lease. That private handoff holds the candidate until
exactly one `publish()` or `abort()`. Prepublication load/create/claim failure
aborts the handoff, releases only the candidate, and leaves the old tree, lease,
slot and usable facade unchanged. The `RunControlState` setter either fails
before assignment or publishes the candidate pointer. Immediately after a
successful setter call, the coordinator calls the handoff's non-failing
`publish()`: it replaces the slot's current lease exactly once and then releases
the old claim. The public immutable result contains no lease or handoff object.

After an extension has allowed fork/clone or fresh replacement, a child/fresh
file may remain after any later creation, claim, publication, or rebuild failure;
a failed creation write is not promised to have a valid header or complete
branch. Strict-load failure creates no new artifact. The rebind is state-first:
once it has published the new pointer, rollback is not claimed. A rebuild
failure then retires/closes the public lifetime before raising
`ProductSessionTransitionError`; its failure has `published=True` and the
selected target, and only the existing post-close snapshot/close semantics
remain. Facade teardown calls the slot's idempotent `finish()`, which releases
the adopted candidate; the old claim was already released by `publish()`. If the
tree setter fails before assignment, the handoff aborts and teardown is not
required. A prepublication failure has `published=False` and retains the old
target.

For D6a create/open, `product_api.py` creates this neutral slot around the
initial lease before native lifetime composition and remains the lifecycle
caller of `finish()`. The prepared native lifetime binds that exact slot once to
the coordinator port before any public transition. Native wiring creates and
binds a slot for the RPC lifetime's initial persistent tree before accepting input;
its fatal teardown uses the same `finish()` path. The registry and slot use one
documented lock order, and no caller reads or swaps their mutable lease fields
directly.

At public true-idle the accepted, reserved, and settling queue is empty. The
coordinator reuses that queue, controller and stable external abort view for the
facade lifetime; it neither detaches the view nor settles retired-tree work.
The synchronous construction-thread facade proves that external-idle boundary
before it calls the coordinator; its transition body never holds the queue or
admission guard across an extension callback, filesystem operation, lease
handoff, tree publication, or rebuild. A separate private admitted-control port
is reserved for D6b3's already-claimed RPC control operation.
History rebuild clears the current existing tree-bound extension inputs/outboxes.
For D6b3 an RPC command can be the admitted native control claim, so the port
also exposes a private admitted-control call path; public methods use only its
external true-idle entry.

D6b1's exact write set is `src/pipy_harness/product_api.py`,
`src/pipy_harness/sdk.py`, `src/pipy_harness/native/session_tree.py`, new
`src/pipy_harness/native/repl/session_transition.py`, and
`src/pipy_harness/native/repl/wiring.py`; tests are
`tests/test_product_session_api.py`,
`tests/test_native_coding_session_fork_clone.py`, and
`tests/test_native_extension_lifecycle.py`; documentation is these five D6b0
documents plus `CHANGELOG.md`. It creates the registry/coordinator/common port
and implements only fork/clone regions. D6b2's exact write set is
`src/pipy_harness/product_api.py`,
`src/pipy_harness/native/repl/session_transition.py`, and
`src/pipy_harness/native/repl/wiring.py`; tests are
`tests/test_product_session_api.py`,
`tests/test_native_coding_session_lifetime.py`, and
`tests/test_native_extension_lifecycle.py`; documentation is these five D6b0
documents plus `CHANGELOG.md`. It implements only fresh/switch operation regions
and must not change the D6b1 result schema, lease registry or fork/clone
regions. These are serial single-writer slices; neither edits RPC files or
handlers. D6b3 alone changes `src/pipy_harness/native/automation/rpc.py`,
`src/pipy_harness/native/coding/session_controller.py`,
`src/pipy_harness/native/repl/wiring.py`,
`tests/test_native_automation_rpc.py`,
`tests/test_native_coding_session_controller.py`, and the RPC/architecture
contract after both public operations exist.

## Current limits and JSON/RPC

Public D6b product-session transitions now ship: `fork`, `clone`,
`new_session`, and strict `switch_session`; RPC uses the same transition owner.
Public steering queues, model/thinking controls, manual compaction and extension
UI bridging remain later work. The product API supports a fixed observer and
explicit provider injection. Live provider dogfooding and semantic-summary
quality remain unverified by the synthetic acceptance tests.

[JSON Mode](json.md) and [RPC Mode](rpc.md) are the out-of-process headless
surfaces for process isolation, JSONL framing and mid-turn controls. Product
embedding, JSON/RPC and `--print` reuse the canonical coding session and agent
loop. RPC owns transport framing, correlation and projection; native
queue/control owns RPC admission, reservations, abort and settlement. See
[Automation & RPC](automation-rpc.md) for that contract.

## Privacy and storage

The product session API and JSON/RPC events are full-content surfaces. The
injected native product tree is private and full-content; default embedding is
ephemeral. The compatibility API's `pipy-session` workflow archive remains
metadata-first and excludes prompt, assistant, tool and file bodies by default.
These stores and their policies remain separate.

## D2 implementation contract

This is the implemented product-session contract. D2a provides the internal
persistent lifetime and D2b exposes the supported public API.
[The backlog](backlog.md) owns task status. The internal lifetime preserves D1's
guarded run and semantic-preparation contracts.

Provide a distinct `create_product_session(...)` entry point. Construct one
persistent synchronous product lifetime and drive it on its construction thread.
Reuse `CodingSessionState`, `CodingInputQueue`, `CodingSessionController`, current
provider/settings/trust/resource composition and fixed canonical event
projections. The initial factory requires workspace and an explicit tool-capable
`ProviderPort`; tools/settings/resources/tree/observer inputs and
`load_context_files: bool = True` remain optional.
Callers never supply streams, terminal factories or private
extension candidates. The existing startup-candidate owner remains responsible
for activation cleanup. Default to an ephemeral product tree and no implicit
workflow archive; explicit private-tree injection enables persistence.

An omitted provider does not silently select a fake or reproduce CLI catalog
policy. Catalog-backed callers can construct and inject a provider through the
existing provider-construction boundary. Automatic configured selection is outside
this initial API; it is not a prerequisite for embedding a real provider.

### Shared preparation prerequisite

D2p supplies reusable internal methods within `CodingSessionAdapter` in
`adapters/native.py`; the public factory delegates to them.
`prepare_session_context(cwd)` accepts an expanded, resolved and validated
workspace directory and resolves the
provider, fail-closed default settings (`project_trusted=False`), system prompt,
and instruction/skill composition. Its private prepared
value retains the provider and settings identities. `build_session(context)`
uses that value and the adapter's configured options to construct `CodingSession`
without entering its lifetime. Call both methods on the same configured adapter,
using one adapter per lifetime; injected trees, activation batches, cancellation
and other mutable inputs retain their existing ownership requirements. The D2b
factory validates and normalizes its workspace before calling preparation.
Preparation remains in this existing composition owner; callers do not copy the
constructor mapping or move it into the narrower workspace-instruction loader.

The stream adapter emits `native.workspace_context.loaded` after successful
preparation and before session construction, preserving its archive emission
and failure ordering. A preparation failure emits no context event; a failing
event sink prevents construction; constructor failures follow the context event.
Shared preparation itself creates no workflow record or archive events. D2b uses
`default_workspace_instruction_loader` by default, matching normal CLI context
loading; `load_context_files=False` selects `empty_workspace_instruction_loader`,
matching `--no-context-files`. This switch controls AGENTS.md/CLAUDE.md context-file
discovery independently of project trust. Trust continues to gate project
system-prompt defaults, settings and resources through their existing seams;
it does not become a new instruction-file filter. The direct adapter's default
empty loader remains unchanged. D2p compares stream and shared preparation with
the same loader/settings/options, including untrusted project resources and
injected providers. D2b tests separately pin default instruction loading and the explicit opt-out.
Preparation and wiring use the same settings instance; injected settings retain
their explicit trust decision. The one-shot CLI runtime is unchanged.

### API ownership and cancellation

| Operation | Minimal contract |
| --- | --- |
| Submit | Construction-thread-only, non-reentrant, nonempty content; preserve multiline text, run extension commands, `input` hooks and skill/template expansion as Pi's `prompt()` does, and no built-in command or `!` shortcut. Admit through the existing queue and drive through extension continuations to true idle. Preserve one state/history across calls. |
| Observe | One canonical sink fixed at construction, synchronous existing composite order, full-content private events, no replay/subscriber registry. Preserve callback failure semantics. |
| Cancel | Sole cross-thread method; signal the current accepted operation through canonical cancellation. Idle cancel is harmless and cannot poison the next submit. |
| Snapshot | Detached immutable state projection on the construction thread while idle; reject observer reentry. Do not infer arbitrary-thread coherence from partially locked counters. |
| Close | Idempotent construction-thread idle disposal/context-manager exit through existing lifecycle, effect and generation owners; later submit refuses. Fatal driver exit uses the same retirement path. |

Callbacks have no promised thread affinity: provider deltas may originate on a
worker. They may request cancellation, but may not submit, close or read a
thread-confined snapshot. Cancellation closes admission to new deltas without
promising that previously entered synchronous callbacks have already returned.
D2 uses the existing provider/tool execution workers and adds no product-driver
thread, mailbox, second queue, mutable event-built history, or async loop.

The small product facade belongs at harness level in `pipy_harness/product_api.py`,
alongside `sdk.py`. It owns composition of `CodingSessionAdapter`, the injected
provider, internal I/O and the entered native lifetime. `sdk.py` re-exports the
supported factory and API types. The facade calls the existing private
`CodingSession._open_lifetime` as-is; callers of the public factory never use that
internal seam themselves. No `native.*` module imports the product facade or SDK.
Native coding and
agent cores do not import the adapter; existing automation entrypoints retain
their adapter composition. `native/coding/product_session.py` remains the existing
state-first
persistence coordinator. Reuse `CodingSessionState.result_snapshot()` and its
frozen projection; do not reconstruct history or counters from events. Started
lifetime closed/result state stays with the D2a controller owner.

The facade's mutable concurrency state is limited to entry confinement. Managed
operation admission, settlement and cancellation are native queue-owned. The
required reader/writer inventory is:

| State | Readers and writers | Boundary |
| --- | --- | --- |
| Construction-thread identity and entry-in-progress guard | Construction, submit, snapshot, close/context entry/exit, including calls made by observers or diagnostics | Identity is immutable; check thread before reading owner-thread state. Install the entry guard before callbacks and retain it through cleanup; synchronous reentry refuses. |
| Managed operation reservation and cancellation latch | `CodingInputQueue` atomically admits/claims and settles the exact token under its existing guard; cancel captures the queue-owned latch and signals it after unlock | Each operation uses a fresh latch. A stable native signal view is bound once to the exact queue after successful startup; its binding lock protects only queue-reference publication/capture. Latch observation and callback registration happen after both guards are released, so delayed work on an old latch cannot affect the next operation. |
| Conversation, queue, generation and lifecycle state | Existing coding/queue/controller/effect owners | Preserve their current guards and per-run witnesses; the facade adds no second mutable owner. |

The accepted-abort callback primitive lives in `native/cancellation.py`; it was
moved unchanged from RPC. RPC imports it without
changing queue admission, reservations, settlement or abort clearing. The facade
does not import RPC. `ProductSession` does not reuse or clear a retired
operation's latch.

Headless provider and semantic-summary cancellation already use canonical
execution. Model-tool cancellation connects the existing external-abort
signal to `ToolInterruptWaiter` in `repl/turn_leaves.py` and selects it in
`repl/loop_step.py` when no terminal exists and an abort signal is installed.
Headless runs without that signal retain direct tool execution, including current
print/JSON paths. Reuse the canonical tool worker,
ordered completion/cancellation, output admission and bounded cleanup; do not
create another executor. Production model-driven bash already consumes that
cancellation event. Arbitrary extension tools remain cooperative. This work is
distinct from D7's direct RPC bash path through `command_sandbox.py`.
The shared headless composition also enables canonical model-tool interruption
for RPC's active-run abort, with focused transport regression coverage; its
admission/settlement and event/correlation owners remain unchanged. D2b updates
`docs/automation-rpc.md`, the user-facing `docs/rpc.md` and `CHANGELOG.md` alongside
SDK/architecture/harness documentation for this behavior.

Executable D2b tests must cover cancellation during provider, semantic-summary
and model-tool execution, cancellation racing with settlement, harmless idle
cancel and a successful next submission. Preserve existing RPC behavior when
rehoming the signal, including accepted-abort replay and delta-admission ordering.

Composition supplies internal headless I/O adapters: discard rendered transcript
presentation and forward diagnostic text to an optional construction-time
`diagnostic_sink`. Do not accumulate unbounded hidden stream buffers. Without
that sink, diagnostic text is intentionally dropped; structured run failures
remain observable through the existing state/result projection. Canonical events
alone do not contain compaction notices or extension diagnostics. D2b supplies
that adapter seam and focused diagnostic-delivery tests.

Callers must use the context manager or explicitly close the idle session.
Dropping an unclosed object does not guarantee shutdown hooks or retirement;
D2 promises no garbage-collection/thread-unsafe finalizer. This caller obligation
does not weaken cleanup on a driver failure or explicit close.

D2a implements explicit idle yield and a persistent lifecycle in the existing
controller/composition seam. `CodingSession._open_lifetime` is internal and still
takes composition streams; it is not the supported SDK factory. Its prepared
handle seeds the existing coding queue and drives it without reading fresh input
until the controller settles and re-polls to idle. The prepared adapter and
candidate-scoped composition live in existing `repl/wiring.py`; the facade
supplies only its explicit conversion callback. The stream-driven `run_loop` delegates to that same
owner and preserves its startup, EOF, fatal-return, settlement and shutdown
ordering. Idle is not EOF: yielding between submits must neither finalize nor
close the session. Preserve startup-failure cleanup and existing extension
candidate ownership. The startup-candidate scope surrounds the complete lifetime,
including all idle intervals and disposal. Closing a failed-startup handle also
prevents subsequent driving. Each agent run releases its witness before idle;
a later run captures current context without reinitializing session state.
D2b provides the supported factory/facade, thread-entry checks,
cancel linkage, immutable snapshots and two-turn headless acceptance.

The acceptance scenario uses a recording fake provider and real bounded tools in
a temporary workspace. Submit one write workflow, then read/check in a second
submission. Assert actual file/check results, the complete first exchange in the
second request exactly once, accurate state, balanced ordered events, one startup,
no intermediate shutdown and one shutdown on repeated close. Separate tests pin
blocked-provider cancel followed by successful submit, idle cancel, foreign-thread
and reentrant refusal, observer failure and startup/fatal cleanup. Preserve D1's
state-first persistence behavior rather than inventing rollback.

D5a later extends the shared owner before RPC migration. Its guarded inventory
must include RPC active/reserved state, steering/follow-up queues, prompt admission,
ended-run settlement/next reservation, abort clearing and EOF/drain. Preserve
steering-first one-per-boundary delivery, classified raw content, truthful pending
counts and `isStreaming`, no false-idle admission window, and one true-idle event.
Remove old transport writers as each family migrates; leave framing/correlation
in RPC. Model/thinking and compaction/retry controls stay D5b–d.

### D5a1 external admission mechanism

This internal D5a1 mechanism is implemented but remains unavailable as an SDK
control surface. The existing `CodingInputQueue` owns dedicated external steering
and follow-up FIFO lanes plus one reserved/active operation under its existing
coding-effects RLock. It does not reuse extension lanes or add another mutable
queue owner. All reads, snapshots, admission, claim, settlement and abort capture
of these fields use that same guard. Immutable results may leave the guard;
provider execution, cancellation callbacks, frontend output and lifecycle hooks
must not run inside it.

Admission validates exact immutable content and the closed delivery kind before
mutation, preserving content including whitespace, slash/shell prefixes and
newlines. An ordinary idle prompt reserves the active slot; an ordinary prompt
while active joins its steering lane when requested, otherwise its follow-up
lane. Explicit steering/follow-up admissions retain that classification even when idle. The reserved request keeps
an ordinary idle prompt distinguishable from a classified queued prompt; this
mechanism performs no local command parsing. An idle classified admission
reserves that admission immediately. Pending counts and lane snapshots exclude
the reserved item. Each reservation receives an opaque identity tied to this
queue and a fresh accepted-abort latch. Reservation is already active for state
reporting; claiming its content once does not create an idle interval.

Only the exact current reservation may be claimed, once. Only its valid claimed
operation may settle. A stale, foreign, duplicate or unclaimed settlement must
leave every field unchanged. Successful settlement retires that operation and,
in the same guarded transition, reserves at most one pending message, steering
first and FIFO within each lane. Its immutable result reports the next reservation
or idle from that transition. This result is not authority to emit a later public
`agent_settled`: D5a2 must specify serialization with concurrent admission first.

Abort atomically discards pending steering, preserves pending follow-up and
captures the exact current latch, including a not-yet-claimed reservation. It
signals that latch only after releasing the queue guard; the operation must be
entered without a caller-held queue guard. The latch is never cleared and reused.
If settlement promotes another reservation before delayed signaling, only the
captured old latch is affected. Idle abort does not poison a later admission.
Aborting a reservation does not discard its accepted content or release the slot;
its claimant observes cancellation and must eventually settle it. No callbacks
are registered or invoked while holding the queue guard.

D5a1's classified managed lanes remain unavailable as SDK controls. D5a2b adopts
the same owner only for ordinary `ProductSession` operations through its atomic
idle-only entry; existing selection methods, external ports, active-loop delivery
and extension clearing remain as implemented. Direct queue tests pin
content/kind identity, concurrent admission versus settlement without false idle,
claim/settle rejection without mutation, pending counts, abort versus promotion,
callback execution outside the guard, fresh-next-reservation cancellation and
extension-lane isolation, steering-first FIFO promotion and harmless idle abort.
The adoption does not add readiness, EOF/sealing/close or event projection
semantics. Full-content values stay private product data and never enter workflow
archive summaries. The one-shot CLI runtime remains unchanged.

### D5a2b product operation adoption

Status: implemented by D5a2b.

D5a2b activates D5a1 for ordinary `ProductSession.submit()` and `cancel()`.
The public thread/reentry, literal-content, diagnostics, result and close
contracts above remain. One accepted operation spans the entire submit-to-idle
drive, including canonical runs and extension settled-hook continuations. It is
not retired at `AgentRunCompleted`, provider completion or an intermediate empty
poll. Cancellation stays accepted across those continuations, as in D2b.

The queue owns one atomic idle-only admit-and-claim entry. It validates content,
refuses an existing managed reservation/pending lane without mutation, then
reserves and claims one fresh operation under its existing RLock. The existing prepared
handle/controller lifetime uses that claim's exact content as a literal seed and
drives the existing step-to-idle loop. Existing selectors and external ports do
not expose managed lanes. This adoption adds no public concurrent admissions.

The former facade active-latch slot is removed. A stable native signal view is
created before composition and bound once to this lifetime's exact queue after
successful startup, before the factory returns. Unbound observation/cancel is
inert and rebinding refuses. Its only binding state is the queue reference,
guarded during publication and capture; the binding guard is released before any
queue method. The view never creates, clears or replaces an operation latch. For
`is_set` and callback registration, the queue captures its exact claimed latch
under the queue guard, then reads or registers on that captured latch after
unlock. Cancellation delegates to the existing guarded abort-capture/after-unlock
signaling. No callback, registration or cancellation signal runs under either
guard. Late unregister/cancel uses the captured old latch and cannot detach or
signal the next operation. Current provider, summary and model-tool waiters remain
the canonical execution/cancellation path.

Successful startup is required before admission. After claim, every exit—seed
failure, drive exception, terminal result or true idle—settles that exact token
once through the queue. Queue settlement finishes before normal facade scope
closure/terminal-result handling; existing driver failure retirement remains in
its controller owner. A missing/stale settlement result is an internal invariant
failure, never a successful idle return: retire/refuse further driving through
the existing lifetime. Preserve any primary exception if this new cleanup also
fails, adding only a bounded diagnostic note; otherwise raise the cleanup failure.
Do not add a second close flag, roll back accepted product history, or invent a
new EOF/sealing/pending-drain policy. Public close remains owner-thread idle-only.

Focused tests prove one token/latch through a settled-hook continuation, no
`agent_end` retirement, exact literal slash/shell content, atomic busy refusal,
cancellation through provider/summary/model-tool paths and across continuations,
idle and delayed-old cancellation followed by a fresh usable submission, and
exact retirement after enqueue/driver/terminal failure. Pin once-only startup/
shutdown, binding refusal, guard-free signal registration/callbacks, and existing
headless import boundaries. Private bridge-only tests may be replaced by equivalent
queue/view ownership tests; do not delete the late-cancel guarantees they pinned.
The one-shot CLI runtime, RPC's current queue/latch/event behavior and private
workflow-archive boundaries remain.
D5a3 owns concurrent control exposure and its distinct per-run RPC settlement
contract; this operation seam does not authorize public event emission.

### D5a3 shared native control and RPC adoption contract

D5a3 is split so the native control seam can be proved before RPC adopts it.
D5a3a adds one internal, transport-neutral control over the existing
`CodingInputQueue`; it does not add a supported concurrent method to
`ProductSession` or change the one-shot CLI runtime. The control owns an outer
admission/publication gate and a stable queue reference, but no parallel active
flag, payload list, token slot or cancellation latch. Queue state remains under
the existing coding-effects RLock. Immutable control snapshots report whether a
reservation is active plus exact steering/follow-up tuples and their pending
count; the active/reserved item is excluded from pending.

The D5a3a seam is now composed privately with each native controller. Its
optional one-shot bridge rides the existing private abort/input carrier, so it
does not create an adapter or SDK option. Current ProductSession and RPC callers
do not supply or consume it: D5a3b remains the sole adoption point.

Prompt admission, explicit steering/follow-up admission, state observation,
claim, exact settlement and abort enter the same outer gate before the queue
guard. Ordinary idle prompt admission creates the reservation; an ordinary
prompt during an active operation uses steering only for an explicit steer
behavior and otherwise follows up. Explicit steering/follow-up retain their kind
when idle. Values preserve exact `ProductContent`, including leading/trailing
whitespace, slash/shell prefixes and newlines. The control returns detached
snapshots or transitions; transport callers never receive a mutable lane or
latch.

The worker bridge claims the exact reservation before provider execution and
retains that claim as the per-run settlement capability. Settlement retires
only that token and promotes at most one successor atomically, steering first
and FIFO. The bridge may temporarily carry the immutable claim and selected
content; it must not create another payload queue or reconstruct content from
line framing.

D5a3a defines one private, one-shot startup/run bridge carried through the
existing pre-composition abort-input side rather than adding a public adapter
option. After successful native composition and session start, wiring publishes
the exact `(control, stable abort view, readiness port)` once and unblocks the
waiting frontend. Startup failure publishes one failure outcome and also
unblocks it; success-after-failure, failure-after-success and repeated publish
refuse. No prompt may be admitted before that outcome.

On the worker thread, the bridge claims one exact reservation at wake selection,
attaches that immutable claim to the selected run, and refuses another claim
until the run closes. The internal `AgentRunSettled` observer consumes and clears that same ordinary
run claim exactly once under the publication gate. Intermediate attempt
`agent_end` visibility never consumes it; manual compaction keeps its separate
claim settlement.
Missing, duplicate, foreign-thread or token-mismatched consumption is a fatal
invariant failure, never permission to settle whichever reservation is current.
If a claimed run exits before `AgentRunSettled`, worker/lifetime cleanup
consumes and settles the same claim once, preserves the primary exception with a
bounded cleanup note, and retires the lifetime. The bridge holds no independent
active flag or cancellation latch; its claim slot is only the run-scoped
capability for the queue-owned reservation.

D5a3a also defines the controller readiness port for the point after extension
settlement, outbox drain and re-poll, but does not activate RPC or expose managed
lanes to current selectors. D5a3b wires that port into the existing loop step.

Lock order is the control admission/publication gate, then the existing
coding-effects RLock. No code may acquire the outer gate while retaining that
inner lock. Release the queue lock before JSONL output, worker wake, provider or
filesystem work, extension callbacks, latch observation/signaling, or callback
registration/invocation. Abort clears pending steering and captures the exact
current latch under the queue guard, then releases both guards before signaling.
Follow-ups remain. A delayed old signal therefore cannot affect a promoted or
later reservation. The coding-effects lock also orders session-tree writes, so
implementation must audit all new entry paths rather than assume only queue
methods take it.

D5a3b migrates RPC admission, state, abort and run-boundary settlement as one
reader/writer change. Before accepting control commands, the RPC worker must
successfully compose its native lifetime and publish the bound control, abort
view and true-idle readiness port through a one-shot readiness handshake. A
startup failure produces the existing bounded failure/teardown outcome; no
provisional transport queue or latch may accept content first.

At internal canonical `AgentRunSettled`, the exact ordinary worker claim is
settled and its buffered terminal `agent_end(willRetry=false)` is written while
holding the outer publication gate, after
the queue guard has been released. If settlement promotes a successor, do not
emit protocol `agent_settled`; write `agent_end`, project one `queue_update` from
the post-promotion snapshot, release the gate and then wake the worker. The next
`agent_start` follows that wake. Public `agent_settled` comes only from the later controller
readiness callback after extension settlement and re-poll found no work. That
callback re-enters the publication gate and rechecks the queue: admission first
suppresses the stale idle record, while idle publication first serializes before
the next command is accepted. This transport event remains distinct from the
extension hook.

NativeRpcServer owns one mutex-guarded pending terminal envelope, cleared on
settlement or fatal callback cleanup. Intermediate `willRetry=true` envelopes
publish without consuming the claim. Backoff cancellation has no new attempt end,
but the same internal logical settlement retires the claim and wakes a successor.
Manual compaction keeps its separate existing claim settlement path.

RPC deletes its `_turn_active`, `_steering`, `_follow_up`, `_abort` and
reservation helpers together with every reader. `get_state` and `queue_update`
project detached native snapshots. Its input channel becomes wake/EOF-only;
framing, correlation, the JSONL writer and direct-bash state stay transport-owned.
A wake and EOF are distinct channel values, and a wake is only a hint: two
admissions that observe the same unclaimed reservation both wake, and run-end
promotion wakes for its successor, so a wake that finds no reservation is
redundant and the worker keeps waiting. Only explicit EOF (or bridge
retirement) ends worker input.
EOF stops intake, waits for native active/pending work using the existing bounded
drain, signals channel EOF once, and preserves current worker/bash joins. This
slice introduces no public close/seal policy.

Tests must pin startup-ready admission, both admission/run-end interleavings,
claim before provider work, exact per-run settlement, one-per-boundary
steering-first FIFO delivery, literal typed content, abort before claim/during
provider or model-tool work/after old settlement, truthful snapshots, and
readiness racing admission. An extension settled-hook continuation must not
produce an intervening protocol idle line. Preserve existing LF-only framing,
response correlation, prompt-success-before-run-events, queue-update visibility,
EOF drain and cleanup tests. D5b model/thinking, D5c compaction, D5d retry, D6
session replacement/public lifecycle, D7 bash cancellation and true in-turn
message injection remain separate tasks.

### D5b RPC model and thinking control adoption contract

D5b removes RPC's local model/thinking answers and binds a private configuration
port from the existing `ProviderMutationEffects` owner into the D5a startup
outcome. The outcome is not ready until both the native queue control and this
port are bound, so command intake cannot observe a partially composed session.
The port exposes immutable model/thinking/catalog projections and bounded
operations. It never exposes the provider-state object, coding-state object,
catalog, settings, locks or provider constructors to the transport.

`NativeReplProviderState` remains the provider/model/thinking owner and
`CodingSessionState` remains the live provider binding used by the next canonical
request. `ProviderMutationEffects` retains detached provider construction,
expected-state validation, atomic publication, model capability checks, footer
refresh and default persistence. RPC serializes commands and projects results;
it does not duplicate those policies. Available-model projection includes the
current custom selection plus catalog rows that are locally available and
tool-capable. Cycling applies the existing `enabledModels` scope over that same
effective set and reports whether the scoped set was used. Every RPC model value
uses the exact immutable projection `{ "provider": string, "id": string }`;
base URLs, headers, compatibility data and other catalog internals never cross
the transport. Selecting the already active pair is an idempotent success with
no provider construction, persistence write or event.

Mutations are idle-only. Capture the expected queue and configuration values,
prepare fallible provider work without the native-control gate, then enter the
D5a gate for one final true-idle check and the existing provider-mutation commit.
The lock order is native-control gate, coding-effects/mutation-I/O lock, then the
session/generation mutex. No provider construction, filesystem I/O, JSONL output,
callback, latch signal or worker wake occurs under the native-control gate. If a
prompt is admitted or reserved during preparation, admission wins and the
configuration operation returns a correlated failure without changing live or
durable state. Once the in-memory commit succeeds, later prompts observe the new
binding. Existing state-first handling applies to post-commit presentation,
default-persistence and thinking-entry failures: report bounded diagnostics but
do not claim that an already live mutation failed.

`set_model` and `cycle_model` publish provider state and the coding binding
together through the existing prepared mutation. Like Pi `setModel`, a model
switch keeps provider-visible coding history; it installs a new usage
accumulator. The prior thinking level is clamped through
the existing model-capability helper for the selected model. If the effective
level changes, the existing persistence boundary attempts one durable
thinking-level append before returning the successful owner result. RPC then
writes the model command's correlated response followed by one
`thinking_level_changed` event. No effective thinking change means neither the
append nor the event occurs.

`set_thinking_level` and `cycle_thinking_level` accept only levels supported by
the selected model, construct the replacement provider for that same selection,
and atomically refresh only the provider object in the existing coding binding.
Thinking-only rebinds retain provider-visible history, the usage accumulator and
its counters. The owner appends one durable thinking-level entry only when the
effective value changes.
`get_state` obtains model and thinking from one immutable owner snapshot; RPC has
no `_thinking_level` cache. A successful thinking command writes its correlated
response before `thinking_level_changed`; a no-op produces no event. D5b adds no
model-change protocol event.

An injected provider without `NativeReplProviderState` is an explicit static
fallback, not a second mutable owner. It exposes a singleton current model,
accepts only that same model, returns `null` for model/thinking cycles, reports
`off`, rejects unsupported non-`off` levels, and never promises that a provider
can be rebuilt. Public `ProductSession` and one-shot CLI runtime semantics
remain unchanged.

### D5c RPC compaction-control adoption contract

D5c exposes the already implemented semantic-compaction owner to RPC without
putting summary policy, provider execution, durable tree state, or settings
ownership in the transport. A second private, once-bound compaction port joins
the D5a startup outcome beside the D5b configuration port. Readiness is complete
only when the queue control, abort view, readiness port, configuration port, and
compaction port are all present. The port exposes immutable state and bounded
operations; RPC never receives `ProviderMutationEffects`, `SettingsManager`,
`CodingSessionState`, `NativeSessionTree`, provider objects, or their locks.

Manual RPC compaction is an asynchronous worker operation. The RPC reader first
validates `customInstructions` as absent or an exact string, then atomically
admits one private compaction operation only when the D5a native control is truly
idle: there is no active/reserved operation and no queued steering or follow-up.
Busy admission returns one correlated failure and emits no compaction event. A
second compaction request is not queued. Once admitted, the existing
`CodingInputQueue` active slot owns the operation token and fresh abort latch;
the worker claims that exact token and carries it until compaction settles. The
operation is not encoded as `"/compact"`, is never provider-visible, and does not
create another queue, active flag, cancellation source, or policy owner.

The worker invokes `ProviderMutationEffects.compact_context` with trigger
`manual`, using its existing extension gate, complete history/tree/generation
witness, private no-tool provider request, canonical retry and cancellation,
guarded acceptance, and state-first persistence. Nonempty custom instructions
are appended verbatim as additional focus to the private summary request; they
do not replace the standard continuity instructions. Empty text is equivalent
to no additional focus. The instruction itself is not appended to the product
tree or metadata archive. The accepted generated summary remains a full-content
native-session value and may be returned only through the explicitly requested
full-content RPC operation.

Manual lifecycle ordering matches the protocol's awaited command shape. After
the worker claims the operation it writes `compaction_start` with reason
`manual`, performs no JSONL output while summary work or an owner lock is held,
then settles the exact claim and publishes `compaction_end` followed by the
correlated `compact` response under the D5a publication gate. A promoted prompt
is reflected by the normal queue projection and is continued directly by the
same worker only after those records. Successful `compaction_end.result` and
response data carry the same immutable `CompactionResult`: generated `summary`, exact durable
`firstKeptEntryId` for a persistent session, and the owner's nonnegative pre-cut
`tokensBefore` measure; optional `details` may contain only bounded counts or
measurement metadata. An explicitly non-persistent native session may compact
successfully with `firstKeptEntryId: null` and performs no durable append. A
persistent session still refuses a cut with no resolved origin. Summary-provider
usage and private retry/delta events remain excluded.

No-cut, extension-veto, budget, provider, retry-exhaustion, or stale outcomes
emit a paired end event with no `result`, `aborted: false`, `willRetry: false`,
and a bounded content-free `errorMessage`, followed by a correlated error
response. Abort before claim invokes no summary hooks or provider work. Abort
during summary generation reaches the claimed operation's canonical waiter,
publishes no state/tree transition, and ends with `aborted: true`, no result or
error message, and a correlated cancellation error. A late abort cannot affect a
promoted operation. Existing state-first persistence remains deliberately
non-transactional: if live acceptance succeeds and durable append then fails,
`compaction_end` includes the accepted result plus a fixed persistence-failure
message, the correlated response is an error, and subsequent state/context
reflects the accepted in-memory cut. There is no rollback or hidden retry.

Automatic compaction stays in canonical request preparation; it is never
enqueued as an RPC control operation. A narrow observer around the existing
owner emits `compaction_start` only when pressure selects a real summary attempt
and emits exactly one matching `compaction_end`. Legacy message/byte pressure
maps to public reason `threshold`; known-window estimated preflight pressure maps
to `overflow`. Both use `willRetry: false`: pipy continues preparation of the
same accepted run after a successful preflight cut and has no Pi-style
post-response compact-and-retry path. Automatic lifecycle records always carry
`result: null`, including accepted-but-persistence-failed work: generated
summaries, origins, token measures, private retry/delta events, and usage stay
inside the owner. During automatic work `isStreaming` and
`isCompacting` are both true; during claimed manual work only `isCompacting` is
true. The compaction owner guards every activity-state reader and writer, and
the observer cannot emit after operation retirement.

`set_auto_compaction` accepts only an exact boolean and calls a dedicated
precedence-aware `SettingsManager` mutation for `compaction.enabled`. If the
requested value already equals the effective policy, it is an idempotent success
without a write. Otherwise the owner updates the explicit trusted-project value
when that writable layer currently supplies the key, or the global fallback
when no higher writable layer supplies it. A conflicting CLI/environment
override cannot be changed by RPC; the owner refuses before writing either file.
The command response follows successful atomic file replacement and in-memory
publication, and a success must leave the effective value equal to the request.
Failure returns a correlated error and leaves the prior effective value. The
operation may run while an agent turn is active: the settings lock linearizes it
against policy capture, so already captured preparation uses its old immutable
value and a later capture uses the new value. `get_state` reads
`autoCompactionEnabled` from that same effective owner and `isCompacting` from
the guarded compaction activity projection; RPC deletes its local compaction
flag. Test configuration roots must be isolated and the user's theme/settings
left intact.

The control gate remains outermost whenever queue admission, exact settlement,
and publication are combined. Release the queue/coding-effects locks before
provider or filesystem work, extension callbacks, JSONL output, worker wake, or
latch signaling. EOF uses the existing bounded drain and waits for a claimed
manual compaction plus any promoted prompt. Manual compaction synthesizes no
`agent_start`, `agent_end`, or `agent_settled`; `compaction_end` is its operation
boundary. Public `ProductSession`, the one-shot CLI runtime, terminal
`/compact`, session replacement, retry controls, direct bash, and archive schema
remain unchanged.

### D5d RPC retry-control adoption contract

D5d removes RPC's transport-local retry toggle and connects both retry commands
to existing owners. `set_auto_retry` accepts an exact boolean and uses a dedicated
`SettingsManager` operation for the effective `retry.enabled` value. The operation
is idempotent when the effective value already matches. Otherwise it writes the
trusted project layer only when that layer explicitly supplies the key, falling
back to the global layer; it refuses a conflicting CLI/environment override
without writing. The settings I/O lock covers layer selection, atomic replacement,
publication, and the effective-value postcondition. Policy already captured for
an ordinary request is immutable; a successful mutation affects its next policy
capture.

The product composition root also constructs one stable private retry-control
port and includes it in the complete native readiness outcome. RPC may request
`abort_retry` through that port, but cannot inspect or mutate retry phase state.
Canonical `ProviderTurnExecutor` execution for an ordinary product request is the
only path that installs an exact active capability. It is installed before the
matching `auto_retry_start`, remains active across delay, guarded reissue
admission, and the reissued provider phase, and is retired atomically when the
result becomes fixed. Private semantic-compaction and branch-summary execution
do not install it. Since DF1-F4 every provider's ordinary request can install
it, because every provider is retried.

The capability reuses the accepted turn's ordered cancellation mechanism; it is
not a second run abort latch. Exactly one side wins a race between retry abort and
result fixation. An accepted retry abort wakes delay/provider waits, prevents any
later attempt, emits one unsuccessful `auto_retry_end`, and proceeds through the
ordinary cancelled run settlement. Once retirement wins, a concurrent or later
command is a successful no-op and cannot affect the surrounding ordinary provider
phase, a promoted queue item, or a later run. Activation and retirement are
paired on every callback, admission, provider, cancellation, and cleanup exit.
No control/settings/queue/coding lock spans callbacks, wake signaling, provider
I/O, or JSONL output.

RPC projects Pi's retry sequence: each reissue has one `auto_retry_start`, and
the sequence has one `auto_retry_end` (DF1-F4; an intermediate failed reissue
retires its capability without an auto-retry end event). Each failed attempt now
closes its message/turn/agent visibility before another retry (DF1-F4b), with
attempt-local `agent_end.messages`. Internal `AgentRunSettled` alone publishes the
SDK cumulative final result and retires ordinary RPC claim ownership. Cancelling
backoff retains the error assistant and produces CANCELLED logical settlement
with its original reason, without a new aborted assistant or attempt agent_end. Command responses remain correlated, but `abort_retry` response order is not
a synchronization guarantee for asynchronous events. `get_state` adds no retry
activity field. Generic `abort`, queue ownership, eligibility, attempt counters,
provider transport fallback, summary privacy, the one-shot CLI runtime, and the
public product-session API remain unchanged.

D6 owns resume/replacement and broader close semantics. D6c migrates one
entrypoint at a time, then removes replaced compatibility surfaces and their
dedicated implementation/tests when callers are gone. D6c11 removed the Python
one-shot facade outright; `NativeHarnessCompatibilityRuntime` remains the direct
CLI runtime, with no semantic conversion to product sessions.

### D6a public product-session reopen contract

D6a ships one explicit `open_product_session(...)` factory for reopening a
specific durable native product-session file. The factory is keyword-only and
requires `workspace: Path`, `session_path: Path`, and an explicit tool-capable
`ProviderPort`. It accepts the same optional tools, settings, resources,
observer, diagnostic sink, and context-file loading switch as
`create_product_session(...)`. It does not add session-id lookup, recent-session
selection, or an in-place operation on an existing `ProductSession`.

The factory validates and resolves the workspace using the existing creation
rules and canonicalizes the existing session path before acquiring ownership.
It opens exactly that native-session JSONL through a strict opt-in
`NativeSessionTree.open` mode and requires the session header's stored cwd to be
absolute and resolve to the same workspace. Strict loading rejects malformed
JSON, non-object records, invalid or unknown entries, duplicate headers or IDs,
and invalid parent/compaction ancestry rather than skipping them. The current
permissive loader remains the default for existing internal and CLI callers. A
missing or malformed file, invalid argument, or workspace mismatch fails before
composition, extension activation, provider work, or durable append. Reopen
then delegates to the same internal create-with-tree path as explicit tree
injection; callers cannot supply a second tree authority.

The product facade owns one private process-local registry keyed by the
canonical persistent session path. `open_product_session(...)` claims that path
before loading. `create_product_session(..., tree=...)` claims the same key when
the injected tree is persistent, so two public lifetimes cannot append through
separate in-memory trees or evade exclusion through a relative path or symlink
alias. A conflicting active lifetime refuses before composition or mutation.
The exact lease is attached to the facade before callback-bearing startup and
released once only after startup failure, terminal retirement, explicit close,
or context exit. No registry guard spans tree parsing, composition, callbacks,
provider work, persistence, or cleanup.

This lease defines supported in-process public-factory ownership. Direct
internal `NativeSessionTree` use and coordination with another OS process remain
caller responsibilities; D6a does not introduce a cross-process locking format.

Reopen creates a fresh runtime lifetime over the existing durable conversation.
The active leaf's canonical messages, prior compaction summary, retained-user
anchor, and tree identity are reconstructed by the current tree/product-session
owners. The explicitly supplied provider remains authoritative; reopen does not
silently select a provider or thinking level from tree metadata. Historical
agent or extension events are not replayed. New accepted exchanges append to the
same file once, and the new lifetime emits one current `session_start` and one
`session_shutdown` through the existing extension lifecycle.

`ProductSession.close()` does not gain concurrent or replacement semantics. It
remains an idempotent, construction-thread, non-reentrant idle disposal; its
detached snapshot remains readable, and later submit refuses. Startup failure,
extension activation failure, terminal driver exit, explicit close, and context
exit continue through the one native lifetime owner. Its existing output gates,
exact queue settlement, tree locking, and stable cancellation view prevent late
writes or a delayed cancellation from reaching another reopened lifetime.

The reopened tree is full-content private product state. Reopen creates no
workflow-archive record and copies no tree content, path, events, or diagnostics
into metadata-only session summaries. Explicit tree injection remains supported,
and the one-shot CLI runtime, RPC, terminal resume/fork/clone, provider
construction, and resource/trust policy keep their existing semantics.

The D2 owners are the existing adapter preparation, the small outer facade
and `sdk.py`, the shared cancellation primitive and headless waiter composition.
Use D2a's lifetime without moving its ownership. Never copy prompt/resource
composition into the facade. Update architecture,
harness contracts and release notes with behavior changes. Validate focused
controller/API/event/lifecycle tests, `just check`, `just docs-build` and
`git diff --check`; controller/input changes also need PTY smoke.
