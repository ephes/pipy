"""The built-in ``pi.compaction`` task: manual compaction when idle (DE29b).

Adapted from Pi durable ``harness/compaction.ts`` and ``harness/live.ts`` at
f9a26365568127461c47a07a37dcb42c140a3ac5, MIT Copyright (c) 2025 Mario
Zechner; see UPSTREAM-LICENSE.txt.

:func:`compact` admits a manual compaction in one commit: the task and its
``pipy.live`` status. The task selects a range (``select``), pins the
summarization request in its checkpoint, sends it (``summarize``) and, in the
commit that classifies the answer, records its usage and places the summary
through a ``compaction:<taskId>`` write submission, or fails. A cut before
that commit sends the pinned request again; a cut after it sends nothing.

Placement while busy and the idle drain of a non-empty inbox (DE29c) live in
``compaction_placement.py``. DE29d adds the ``beforeCompact`` hooks of
``select``, the retry of a retryable summarizer error after a durable backoff
(``retry``), the restart limit of every phase, and, in
``compaction_recovery.py``, the cleanup of a faulted or orphaned compaction.
The generation's background threshold (DE29e) lives in
``generation_compaction.py``, as is the blocking one (DE29f1), whose
generation owns the compaction and waits for it: its summary is appended
directly. The overflow one is DE29f2. The pure selection,
serialization and estimate live in ``compaction.py`` (DE29a).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from typing import Any, NoReturn
from uuid import uuid4
from weakref import WeakKeyDictionary

from pipy_harness.native.agent.content import TextContent
from pipy_harness.native.agent.messages import AgentAssistantMessage, AgentStopReason
from pipy_harness.native.agent.provider_retry import is_managed_retry_eligible
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.agent.usage import AgentTokenPricing
from pipy_harness.native.auth_store import ProviderAuthRequestConfig
from pipy_harness.native.catalog import NativeModelSpec
from pipy_harness.native.client_identity import (
    HARNESS_IDENTITY,
    ClientIdentity,
    merge_client_identity,
    validate_client_identity,
)
from pipy_harness.native.http import JsonHTTPClient
from pipy_harness.native.models import ProviderRequest, stopped_at_output_limit
from pipy_harness.native.oauth_providers import OAuthCredentialCache
from pipy_harness.native.provider_construction import ConstructionOptions

from .agent_settings import SettingsSource, reported_settings
from .compaction import (
    COMPACTION_REASONS,
    SUMMARIZATION_SYSTEM_PROMPT,
    CompactionReason,
    select_cut,
    summarized_messages,
    summary_entry,
    summary_prompt,
)
from .compaction_placement import admit_summary
from .generation import PROVIDER_DOC, GenerationError, _assistant, _safe
from .generation_request import compaction_headers
from .generation_transport import execute_provider, owned_call
from .hooks import HookRunner, phase_hooks, scheduler_source
from .inbox import DEFAULT_QUEUE_MODES, QueueModes
from .inbox import queue_modes as checked_modes
from .legacy_import import legacy_summary
from .provider_checkpoint import (
    decode_provider_settings,
    prepare_provider_settings,
    reconstruct_provider,
)
from .provider_inputs import own_construction_inputs
from .provider_settings import (
    decode_options,
    decode_pricing,
    encode_options,
    encode_pricing,
)
from .records import SAFE_INTEGER, safe_integer
from .restart_policy import cut_off_count
from .scheduler import TaskContext, TaskRuntime, TaskTx
from .session_core import Session, SyncTx
from .submissions import LIVE
from .tasks import Task, define_task
from .usage_ledger import USAGE_DOC, add_usage, usage_tree

Tree = dict[str, Any]

COMPACTION_NAME = "pi.compaction"
COMPACTION_VERSION = 1
# A summary request is not tied to a workspace; no adapter reads its cwd.
_SUMMARY_CWD = Path("/")


def _fail() -> NoReturn:
    # Payload-free, as the generation's faults: no provider text persists.
    raise GenerationError("Durable compaction state is incompatible")


# ─── pipy.live compaction status (Pi live.ts) ─────────────────────────────


def _status(live: Any, task_id: int) -> Any:
    for status in live.get("compactions", ()):
        if status["taskId"] == task_id:
            return status
    return None


def remove_compaction_status(live: Any, task_id: int) -> None:
    """Pi ``removeCompactionStatus``: the task's status, and the list once empty."""
    statuses = live.get("compactions")
    if statuses is None:
        return
    for index, status in enumerate(statuses):
        if status["taskId"] == task_id:
            del statuses[index]
            break
    if not statuses:
        del live["compactions"]


# How many automatic compactions may fail in a row before no other starts:
# each attempt is a paid request, and one usually fails for the same reason
# again. A summary, also a manual one, starts the count again.
AUTOMATIC_FAILURES = 3


def automatic_failures(live: Any) -> int:
    """How many automatic compactions failed since the last summary."""
    failure = live.get("compactionFailure")
    if failure is None:
        return 0
    count: int = failure.get("failures", int(failure["trigger"] != "manual"))
    return count


def fail_compaction_status(live: Any, task_id: int, error: str) -> None:
    """Pi ``failCompactionStatus``: record the failure, remove the status.
    Native adds ``failures``, the count of :func:`automatic_failures`, where
    Pi's fields do not tell it."""
    status = _status(live, task_id)
    if status is not None:
        automatic = int(status["trigger"] != "manual")
        failures = automatic_failures(live) + automatic
        live["compactionFailure"] = {
            "taskId": status["taskId"],
            "trigger": status["trigger"],
            "error": error,
            **({} if failures == automatic else {"failures": failures}),
        }
    remove_compaction_status(live, task_id)


# ─── Admission ────────────────────────────────────────────────────────────


def _input(reason: object, instructions: object) -> Tree:
    if type(reason) is not str or reason not in COMPACTION_REASONS:
        raise ValueError("A compaction reason is manual, threshold or overflow")
    if instructions is not None and type(instructions) is not str:
        raise TypeError("Compaction instructions are a string")
    return {
        "reason": reason,
        **({} if instructions is None else {"instructions": instructions}),
    }


def create_compaction(
    tx: SyncTx,
    definition: Task[Any, Any, Any],
    conversation_id: int,
    reason: str,
    instructions: str | None = None,
) -> int:
    """Pi ``createCompaction`` for a conversation-owned compaction: the task
    and its ``pipy.live`` status in the caller's commit. A manual one is not
    background (Pi: ``background`` unless manual)."""
    if type(definition) is not Task or definition.name != COMPACTION_NAME:
        raise TypeError("A compaction runs the pi.compaction definition")
    value = _input(reason, instructions)
    task_id = tx.create_task(
        definition,
        value,
        ownership={"kind": "conversation"},
        conversation_id=conversation_id,
        background=reason != "manual",
    )
    live = tx.doc(LIVE, conversation_id=conversation_id)
    live.setdefault("compactions", []).append(
        {"taskId": task_id, "trigger": reason, "blocking": False, "attempt": 1}
    )
    return task_id


def compact(
    session: Session,
    definition: Task[Any, Any, Any],
    conversation_id: int,
    instructions: str | None = None,
) -> int:
    """Pi ``Conversation.compact``: admit a manual compaction in one commit
    and return its task ID. It summarizes while the conversation keeps
    working; its summary is placed through a write submission."""
    return session.commit(
        lambda tx: create_compaction(
            tx, definition, conversation_id, "manual", instructions
        )
    )


# ─── The pinned request ───────────────────────────────────────────────────


_REQUEST = frozenset({"phase", "attempt", "model", "tail", "firstKept", "provider"})


def _request(record: Tree, phase: str) -> Tree:
    """The ``summarize`` checkpoint: Pi ``SummaryRequest`` with the prepared
    provider settings in place of ``thinkingLevel``/``streamOptions``; the
    ``retry`` checkpoint adds the backoff's ``until`` (DE29d). Checkpoints
    stored before the 1.12 bridge also hold an unused ``maxTokens``."""
    checkpoint = record["state"]["checkpoint"]
    if type(checkpoint) is not dict or checkpoint.get("phase") != phase:
        _fail()
    expected = _REQUEST if phase == "summarize" else _REQUEST | {"until"}
    if set(checkpoint) - {"maxTokens"} != expected:
        _fail()
    if phase == "retry" and (
        type(checkpoint["until"]) not in (int, float)
        or not math.isfinite(checkpoint["until"])
    ):
        _fail()
    model = checkpoint["model"]
    if (
        type(model) is not dict
        or set(model) != {"provider", "modelId"}
        or any(type(value) is not str for value in model.values())
        or type(checkpoint["attempt"]) is not int
        or checkpoint["attempt"] < 1
        or type(checkpoint.get("maxTokens", 0)) is not int
    ):
        _fail()
    safe_integer(checkpoint["tail"])
    safe_integer(checkpoint["firstKept"])
    decode_provider_settings(checkpoint["provider"])
    return checkpoint


def _imported_summary(view: Any, cut: int) -> str:
    """The summary a migrated or copied entry before ``cut`` carries beside
    its messages (``legacy_summary``): the new head ends it, so the new
    summary has to take it in."""
    return legacy_summary(SimpleNamespace(entries=view.entries[:cut])).strip()


def _cut_short(outcome: Any) -> bool:
    return outcome.result is not None and stopped_at_output_limit(outcome.result)


def _summary(message: AgentAssistantMessage, outcome: Any) -> str | None:
    """Pi ``summaryText``: the text of a completed answer without a tool call."""
    if message.stop_reason is not None or message.tool_calls or _cut_short(outcome):
        return None
    text = "\n".join(
        block.text for block in message.ordered_content() if type(block) is TextContent
    ).strip()
    return text or None


def _retry_at(now: float, policy: Mapping[str, Any], attempt: int) -> float:
    """When the retry after ``attempt`` is due: pi-ai ``retryDelayMs``
    (``baseDelayMs * 2^(attempt-1)``, an unsafe delay as MAX_SAFE_INTEGER,
    capped at ``maxAgentDelayMs``, default 60 seconds) after ``now``."""
    try:
        delay = policy["baseDelayMs"] * 2.0 ** min(max(0, attempt - 1), 1023)
    except (TypeError, OverflowError):
        delay = math.inf
    if not (
        math.isfinite(delay) and delay == int(delay) and abs(delay) <= SAFE_INTEGER
    ):
        delay = SAFE_INTEGER
    cap = policy.get("maxAgentDelayMs")
    deadline = now + min(delay, 60_000 if cap is None else cap)
    return int(deadline) if type(now) is int and deadline == int(deadline) else deadline


def _retryable(
    outcome: Any, assistant: AgentAssistantMessage, attempt: int, policy: Any
) -> bool:
    """Pi: a retryable error (``isRetryableAssistantError``; native, as the
    generation, ``is_managed_retry_eligible``) while ``settings.retry``
    allows another attempt."""
    return bool(
        assistant.stop_reason is AgentStopReason.ERROR
        and outcome.result is not None
        and is_managed_retry_eligible(outcome.result)
        and policy["enabled"]
        and attempt <= policy["maxRetries"]
    )


def _summary_failure(message: AgentAssistantMessage, outcome: Any) -> str:
    """Pi ``summaryFailure``."""
    if message.stop_reason is not None:
        return f"Summarization failed: {message.error_message or message.stop_reason.value}"
    if _cut_short(outcome):
        return "Summarization hit the token limit; the summary is incomplete"
    if message.tool_calls:
        return "Summarization attempted to call a tool"
    return "Summarization produced no text"


# ─── beforeCompact (Pi ``hooks.each("beforeCompact")``) ─────────────────────


def _decision(value: object, first_kept: int, reason: CompactionReason) -> Tree | None:
    """A ``beforeCompact`` value: ``None`` (no decision), ``{"decline":
    True}``, or ``{"summary": str}``, returned as the summary entry draft.
    Anything else, or a summary longer than a native user message, raises
    and is reported like a throw."""
    if value is None:
        return None
    if type(value) is dict and set(value) == {"decline"} and value["decline"] is True:
        return {"decline": True}
    if type(value) is dict and set(value) == {"summary"}:
        summary = value["summary"]
        if type(summary) is str:
            return {"entry": summary_entry(first_kept, summary, reason)}
    raise TypeError("beforeCompact returns None, {'decline': True} or {'summary': str}")


async def _before_compact(
    hooks: HookRunner, input: Tree, view: Any, cut: int
) -> Tree | None:
    """Ask the ``beforeCompact`` hooks in order until one decides; a hook
    that raises (or returns something else) is reported and the next one
    is asked."""
    if not hooks.has("beforeCompact"):
        return None
    first_kept = view.entries[cut].id
    compaction = MappingProxyType(
        {
            "reason": input["reason"],
            "entries": tuple(view.entries[:cut]),
            "messages": tuple(summarized_messages(view, cut)),
            "firstKept": first_kept,
            **(
                {}
                if "instructions" not in input
                else {"instructions": input["instructions"]}
            ),
        }
    )
    decision: Tree | None = None

    async def ask(handler: Callable[..., Any]) -> None:
        nonlocal decision
        if decision is None:
            decision = _decision(
                await hooks.call(handler, compaction), first_kept, input["reason"]
            )

    await hooks.each("beforeCompact", ask)
    return decision


# ─── The task ─────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class _Compaction:
    spec: NativeModelSpec | None
    auth_path: Path
    env: dict[str, str]
    runtime_api_key: str | None
    config: ProviderAuthRequestConfig | None
    thinking: str | None
    options: ConstructionOptions
    pricing: AgentTokenPricing | None
    http_client: JsonHTTPClient | None
    identity: ClientIdentity | None
    settings: Any
    queue_modes: QueueModes
    credentials: OAuthCredentialCache = field(compare=False)

    async def _end(
        self,
        runtime: TaskRuntime,
        outcome: Tree,
        failure: str | None,
        on_end: Callable[[TaskTx], None] | None = None,
    ) -> None:
        async def commit(tx: TaskTx, _current: Tree) -> Tree:
            if on_end is not None:
                on_end(tx)  # the ending commit's DE39b report
            live = await tx.doc(LIVE)
            if failure is None:
                remove_compaction_status(live, runtime.task_id)
            else:
                fail_compaction_status(live, runtime.task_id, failure)
            return {"status": "terminal", "outcome": outcome}

        await runtime.commit(commit)

    async def _no_model(
        self, runtime: TaskRuntime, ref: Mapping[str, str] | None
    ) -> None:
        message = (
            "No model is configured"
            if ref is None
            else f"Model {ref['provider']}/{ref['modelId']} is not available"
        )
        await self._end(
            runtime,
            {
                "status": "failed",
                "error": {"message": message, "detail": {"reason": "no_model"}},
            },
            message,
        )

    async def _cut_off(self, record: Tree, runtime: TaskRuntime) -> bool:
        """Pi ``failCutOff`` (U01): a compaction cut off ``restartLimit``
        times in a row fails ``restart_limit`` instead of running again."""
        if not runtime.cut_off_too_often(record):
            return False
        message = f"Compaction was interrupted {cut_off_count(record['restarts'])}"
        from .scheduler_reports import interrupted

        def report(tx: TaskTx) -> None:
            interrupted(tx, runtime, message, "restart_limit", record.get("restarts"))

        await self._end(
            runtime,
            {
                "status": "failed",
                "error": {"message": message, "detail": {"reason": "restart_limit"}},
            },
            message,
            report,
        )
        return True

    async def _place(self, runtime: TaskRuntime, record: Tree, entry: Tree) -> None:
        """Place a summary a hook supplied in its own commit (Pi ``place``)."""

        async def placed(tx: TaskTx, current: Tree) -> Tree:
            if current["state"] != record["state"]:
                _fail()
            return await self._placed(tx, runtime, entry, current)

        await runtime.commit(placed)

    async def _placed(
        self, tx: TaskTx, runtime: TaskRuntime, entry: Tree, current: Tree
    ) -> Tree:
        """Pi ``placeSummary``: a blocking compaction, owned by the generation
        that waits for it (DE29f1), appends the summary; a conversation-owned
        one admits it as a write submission."""
        live = await tx.doc(LIVE)
        remove_compaction_status(live, runtime.task_id)
        if "owner" in current or not automatic_failures(live):
            live.pop("compactionFailure", None)
        # Else a queued summary may still be withdrawn or settle stale: the
        # count of failed attempts ends where it lands (``summary_landed``).
        if "owner" in current:
            placed = await tx.append_entry(entry)
            return {
                "status": "terminal",
                "outcome": {"status": "completed", "result": {"entryId": placed.id}},
            }
        submission = await admit_summary(
            tx._tx, runtime.conversation_id, runtime.task_id, entry, self.queue_modes
        )
        return {
            "status": "terminal",
            "outcome": {"status": "completed", "result": {"submissionId": submission}},
        }

    async def select(
        self, record: Tree, runtime: TaskRuntime, context: TaskContext
    ) -> None:
        if record["state"]["checkpoint"] != {"phase": "select"}:
            _fail()
        if await self._cut_off(record, runtime):
            return
        # Refuses an unadapted hook before the phase does anything else.
        hooks = await phase_hooks(
            scheduler_source(runtime), runtime, context, COMPACTION_NAME
        )
        spec = self.spec
        if spec is None:
            await self._no_model(runtime, None)
            return
        settings = self.settings(runtime)
        from .generation_compaction import runtime_policy

        policy = await runtime_policy(runtime, spec, settings)
        view = await runtime.context(runtime.conversation_id)
        cut = select_cut(view, policy.keep_recent_tokens)
        if cut is None:
            # Pi ``complete``: nothing to compact.
            await self._end(runtime, {"status": "completed", "result": {}}, None)
            return
        first_kept = view.entries[cut].id
        decision = await _before_compact(hooks, record["input"], view, cut)
        if decision is not None:
            if "entry" in decision:
                await self._place(runtime, record, decision["entry"])
            else:
                await self._end(runtime, {"status": "completed", "result": {}}, None)
            return
        tail = max(entry.id for entry in view.entries)
        material = await runtime.memo("pi.compaction.material", uuid4().hex)
        if type(material) is not str:
            _fail()
        seed = snapshot_provider_request(
            ProviderRequest("", "", spec.provider_name, spec.model_id, _SUMMARY_CWD)
        )
        saved = await owned_call(
            partial(
                prepare_provider_settings,
                seed,
                spec,
                auth_path=self.auth_path,
                env=self.env,
                runtime_api_key=self.runtime_api_key,
                config=self.config,
                credentials=self.credentials,
                thinking=self.thinking,
                options=self.options,
                pricing=self.pricing,
                json_client=self.http_client is not None,
                material_id=material,
                # Pi forwards ``settings.stream`` but ``deferred`` (DE45c-R5).
                stream=settings.stream,
            )
        )
        checkpoint = {
            "phase": "summarize",
            "attempt": 1,
            "model": {"provider": spec.provider_name, "modelId": spec.model_id},
            "tail": tail,
            "firstKept": first_kept,
            "provider": saved.to_tree(),
        }

        def pinned(_tx: TaskTx, current: Tree) -> Tree:
            if current["state"]["checkpoint"] != {"phase": "select"}:
                _fail()
            return {"status": "running", "checkpoint": checkpoint}

        await runtime.commit(pinned)

    async def summarize(
        self, record: Tree, runtime: TaskRuntime, context: TaskContext
    ) -> None:
        request = _request(record, "summarize")
        if await self._cut_off(record, runtime):
            return
        ref = request["model"]
        spec = self.spec
        if spec is None or (spec.provider_name, spec.model_id) != (
            ref["provider"],
            ref["modelId"],
        ):
            await self._no_model(runtime, ref)
            return
        cid, first_kept = runtime.conversation_id, request["firstKept"]
        # The context at ``tail`` is immutable: this is the range select chose.
        view = await runtime.context(cid, at=request["tail"])
        cut = next(
            (i for i, entry in enumerate(view.entries) if entry.id == first_kept), None
        )
        if cut is None:
            _fail()
        prompt = summary_prompt(
            summarized_messages(view, cut),
            record["input"].get("instructions"),
            _imported_summary(view, cut),
        )
        session_id: list[str] = []

        async def ensure(tx: TaskTx, current: Tree) -> None:
            # Pi ``ensureProviderSessionId``: also for a conversation that
            # never ran a generation, before the request.
            if current["state"] != record["state"]:
                _fail()
            provider = await tx.doc(PROVIDER_DOC)
            if provider["sessionId"] is None:
                provider["sessionId"] = uuid4().hex
            if type(provider["sessionId"]) is not str or not provider["sessionId"]:
                _fail()
            session_id.append(provider["sessionId"])

        await runtime.commit(ensure)
        saved = decode_provider_settings(request["provider"])
        provider = await owned_call(
            partial(
                reconstruct_provider,
                saved,
                spec,
                auth_path=self.auth_path,
                env=self.env,
                runtime_api_key=self.runtime_api_key,
                config=self.config,
                credentials=self.credentials,
                http_client=self.http_client,
            )
        )
        outgoing = ProviderRequest(
            SUMMARIZATION_SYSTEM_PROMPT,
            prompt,
            spec.provider_name,
            spec.model_id,
            _SUMMARY_CWD,
            available_tools=(),
            session_id=session_id[0],
            cache_retention="none",
            identity=merge_client_identity(HARNESS_IDENTITY, self.identity),
        )
        if context.signal.cancelled:
            return
        # The header hooks run per HTTP request, never stored (DE44ze).
        headers = await compaction_headers(runtime, context)
        outcome, buffered = await execute_provider(
            provider,
            replace(outgoing, provider_header_callback=headers),
            context,
            settings=saved,
        )
        # An abort mark or close: the abort invocation or the reopened task
        # handles the committed state.
        if context.signal.cancelled:
            return
        assistant = _assistant(
            outcome,
            snapshot_provider_request(outgoing),
            saved.pricing,
            buffered,
        )
        await self._classify(runtime, record, request, assistant, outcome)

    async def _classify(
        self,
        runtime: TaskRuntime,
        record: Tree,
        request: Tree,
        assistant: AgentAssistantMessage,
        outcome: Any,
    ) -> None:
        summary = _summary(assistant, outcome)
        entry: Tree | None = None
        failure = None if summary is not None else _summary_failure(assistant, outcome)
        if summary is not None:
            try:
                entry = summary_entry(
                    request["firstKept"], summary, record["input"]["reason"]
                )
            except ValueError:
                failure = "Summarization produced a summary longer than a message"
        usage = None if assistant.usage is None else usage_tree(assistant.usage)
        key = f"{assistant.provider}/{assistant.model}"
        retry = self.settings(runtime).retry
        now = runtime.now()
        until = (
            _retry_at(now, retry, request["attempt"])
            if summary is None
            and _retryable(outcome, assistant, request["attempt"], retry)
            else None
        )

        async def classify(tx: TaskTx, current: Tree) -> Tree:
            # The classifying commit (Pi: one commit records the spend and
            # places or fails), so a cut before it resends, after it nothing.
            if current["state"] != record["state"]:
                _fail()
            if usage is not None:
                add_usage(await tx.doc(USAGE_DOC), key, usage)
            if entry is not None:
                return await self._placed(tx, runtime, entry, current)
            live = await tx.doc(LIVE)
            if until is not None:
                # Pi: the status shows the backoff, scheduled ``from`` and due
                # ``at``, so a client can show its progress; the task sleeps
                # durably. A backoff stored before pipy followed Pi 1.9 has
                # no ``from``.
                status = _status(live, runtime.task_id)
                if status is not None:
                    status["retry"] = {
                        "from": now,
                        "at": until,
                        "error": assistant.error_message or "",
                    }
                pinned = {k: v for k, v in request.items() if k != "phase"}
                return {
                    "status": "sleeping",
                    "until": until,
                    "checkpoint": {"phase": "retry", **pinned, "until": until},
                }
            assert failure is not None
            fail_compaction_status(live, runtime.task_id, failure)
            return {
                "status": "terminal",
                "outcome": {
                    "status": "failed",
                    "error": {"message": failure, "detail": {"reason": "model_error"}},
                },
            }

        await runtime.commit(classify)

    async def retry(
        self, record: Tree, runtime: TaskRuntime, context: TaskContext
    ) -> None:
        """After the backoff's sleep; a run before ``until`` (an early wake)
        sleeps again. The next attempt resends the pinned request."""
        checkpoint = _request(record, "retry")
        if await self._cut_off(record, runtime):
            return
        until = checkpoint["until"]
        if until > runtime.now():
            await runtime.sleep_until(until, checkpoint, context)
            return
        attempt = checkpoint["attempt"] + 1
        pinned = {k: v for k, v in checkpoint.items() if k not in ("phase", "until")}

        async def next_attempt(tx: TaskTx, current: Tree) -> Tree:
            if current["state"] != record["state"]:
                _fail()
            status = _status(await tx.doc(LIVE), runtime.task_id)
            if status is not None:
                status["attempt"] = attempt
                status.pop("retry", None)
            return {
                "status": "running",
                "checkpoint": {"phase": "summarize", **pinned, "attempt": attempt},
            }

        await runtime.commit(next_attempt)

    async def abort(
        self, record: Tree, runtime: TaskRuntime, context: TaskContext
    ) -> None:
        await self._end(runtime, {"status": "aborted"}, None)


def _initial(value: object) -> Tree:
    if type(value) is not dict or not set(value) <= {"reason", "instructions"}:
        raise ValueError("Compaction input is a reason and optional instructions")
    _input(value.get("reason"), value.get("instructions"))
    return {"phase": "select"}


def define_compaction(
    spec: NativeModelSpec | None,
    *,
    auth_path: Path,
    env: Mapping[str, str],
    runtime_api_key: str | None = None,
    config: ProviderAuthRequestConfig | None = None,
    thinking: str | None = None,
    options: ConstructionOptions | None = None,
    pricing: AgentTokenPricing | None = None,
    http_client: JsonHTTPClient | None = None,
    identity: ClientIdentity | None = None,
    settings: SettingsSource = None,
    queue_modes: QueueModes = DEFAULT_QUEUE_MODES,
    credentials: OAuthCredentialCache | None = None,
) -> Task[Any, Any, Any]:
    """The ``pi.compaction`` definition over the generation's construction.

    It summarizes with ``spec``, the model a native generation is bound to
    (native has no per-conversation model getter, see ``generation_agent``);
    without one every compaction fails ``no_model``. ``settings`` (a value
    or a getter) supplies the ``compaction`` policy, read at selection.
    ``queue_modes`` (steering, follow-up) select the users a final boundary
    places when an idle summary drains a non-empty inbox (DE29c); a product
    passes its own. ``credentials`` shares the generation's refreshed login.
    """
    validate_client_identity(identity)
    if spec is None:
        environment = dict(env)
    else:
        spec, config, environment = own_construction_inputs(spec, config, env)
    driver = _Compaction(
        spec,
        auth_path,
        environment,
        runtime_api_key,
        config,
        thinking,
        decode_options(encode_options(options or ConstructionOptions())),
        decode_pricing(encode_pricing(pricing)),
        http_client,
        identity,
        reported_settings(settings),
        checked_modes(queue_modes),
        credentials or OAuthCredentialCache(auth_path=auth_path),
    )
    abort = _safe(driver.abort)
    _DRIVERS[abort] = driver
    return define_task(
        COMPACTION_NAME,
        COMPACTION_VERSION,
        _initial,
        {
            "select": _safe(driver.select),
            "summarize": _safe(driver.summarize),
            "retry": _safe(driver.retry),
        },
        abort,
    )


# The driver of each definition, keyed by its abort handler, whose identity
# a scheduler's captured definition keeps.
_DRIVERS: WeakKeyDictionary[Callable[..., Any], _Compaction] = WeakKeyDictionary()


def compaction_settings(
    definition: Task[Any, Any, Any], provider: str, model_id: str
) -> Callable[[Any], Any] | None:
    """The settings getter a ``pi.compaction`` definition selects with, so
    a generation's threshold reads the same policy (DE29e), when the
    definition summarizes with ``provider/model_id`` (Pi uses one model for
    both); ``None`` otherwise, or for a definition :func:`define_compaction`
    did not build. It takes the reading task's runtime, through which a
    raising getter is reported."""
    driver = _DRIVERS.get(definition.abort)
    if driver is None or driver.spec is None:
        return None
    if (driver.spec.provider_name, driver.spec.model_id) != (provider, model_id):
        return None
    settings: Callable[[Any], Any] = driver.settings
    return settings
