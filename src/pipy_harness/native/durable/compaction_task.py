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

Later slices add placement while busy (DE29c), hooks, retries and the
restart limit (DE29d) and the generation's thresholds (DE29e/f). The pure
selection, serialization and estimate live in ``compaction.py`` (DE29a).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, NoReturn, cast
from uuid import uuid4

from pipy_harness.native.agent.content import TextContent
from pipy_harness.native.agent.messages import AgentAssistantMessage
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
from pipy_harness.native.models import ProviderRequest
from pipy_harness.native.provider_construction import ConstructionOptions

from .agent_settings import SettingsSource, current_settings
from .compaction import (
    COMPACTION_REASONS,
    SUMMARIZATION_SYSTEM_PROMPT,
    compaction_policy,
    select_cut,
    summarized_messages,
    summary_entry,
    summary_max_tokens,
    summary_prompt,
)
from .generation import (
    PROVIDER_DOC,
    USAGE_DOC,
    GenerationError,
    _assistant,
    _safe,
    _usage_tree,
)
from .generation_tasks import GENERATION_NAME
from .generation_transport import execute_provider, owned_call
from .inbox import INBOX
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
from .records import safe_integer
from .scheduler import TaskContext, TaskRuntime, TaskTx
from .session_core import AsyncTx, Session, SyncTx
from .storage import TaskQuery
from .submissions import LIVE, request_key, same_type
from .tasks import Task, define_task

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


def fail_compaction_status(live: Any, task_id: int, error: str) -> None:
    """Pi ``failCompactionStatus``: record the failure, remove the status."""
    status = _status(live, task_id)
    if status is not None:
        live["compactionFailure"] = {
            "taskId": status["taskId"],
            "trigger": status["trigger"],
            "error": error,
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


# ─── Placement (Pi placeSummary through admitSubmission) ──────────────────


async def _busy(tx: AsyncTx, cid: int) -> bool:
    query = TaskQuery(
        {"conversationId": cid, "kind": GENERATION_NAME, "order": "descending"}
    )
    cursor = None
    while True:
        page = await tx.scan_tasks(query, 64, cursor)
        if any(
            cast(Tree, row.to_tree()["state"])["status"] != "terminal"
            for row in page.items
        ):
            return True
        cursor = page.next
        if cursor is None:
            return False


async def admit_summary(tx: AsyncTx, cid: int, task_id: int, entry: Tree) -> int:
    """Admit the summary write ``compaction:<taskId>`` (Pi ``admitSubmission``).

    The internal path design decision 9 names: the host inbox refuses
    ``pi.*`` kinds. Every read precedes the first table write. Idle with an
    empty inbox, the summary is placed at once, or settles ``stale`` when its
    head is older than the newest placed head; otherwise it is queued (DE29c
    places queued summaries at a boundary).
    """
    key = request_key(f"compaction:{task_id}")
    known = same_type(await tx.submission_by_request(cid, cast(str, key)), "write")
    if known is not None:
        return known.id
    items = (await tx.doc(INBOX, conversation_id=cid))["items"]
    queue = bool(items) or await _busy(tx, cid)
    marker = None if queue else await tx.latest_head_marker(cid)
    fields = {"conversationId": cid, "type": "write", "requestId": key}
    if queue:
        row = await tx.create_submission({**fields, "status": "queued"})
        items.append({"id": row.id, "mode": "write", "entry": entry})
        return row.id
    if marker is not None and entry["head"] < safe_integer(marker.to_tree()["head"]):
        stale = {"status": "unanswered", "reason": "stale"}
        return (await tx.create_submission({**fields, **stale})).id
    written = await tx.append_entry(cid, entry)
    done = {"status": "done", "entry": written.id}
    return (await tx.create_submission({**fields, **done})).id


# ─── The pinned request ───────────────────────────────────────────────────


def _request(record: Tree) -> Tree:
    """The ``summarize`` checkpoint: Pi ``SummaryRequest`` with the prepared
    provider settings in place of ``thinkingLevel``/``streamOptions``."""
    checkpoint = record["state"]["checkpoint"]
    if type(checkpoint) is not dict or set(checkpoint) != {
        "phase",
        "attempt",
        "model",
        "maxTokens",
        "tail",
        "firstKept",
        "provider",
    }:
        _fail()
    model = checkpoint["model"]
    if (
        type(model) is not dict
        or set(model) != {"provider", "modelId"}
        or any(type(value) is not str for value in model.values())
        or type(checkpoint["attempt"]) is not int
        or checkpoint["attempt"] < 1
        or type(checkpoint["maxTokens"]) is not int
    ):
        _fail()
    safe_integer(checkpoint["tail"])
    safe_integer(checkpoint["firstKept"])
    decode_provider_settings(checkpoint["provider"])
    return checkpoint


def _summary(message: AgentAssistantMessage) -> str | None:
    """Pi ``summaryText``: the text of a completed answer without a tool call."""
    if message.stop_reason is not None or message.tool_calls:
        return None
    text = "\n".join(
        block.text for block in message.ordered_content() if type(block) is TextContent
    ).strip()
    return text or None


def _summary_failure(message: AgentAssistantMessage) -> str:
    """Pi ``summaryFailure``."""
    if message.stop_reason is not None:
        return f"Summarization failed: {message.error_message or message.stop_reason.value}"
    if message.tool_calls:
        return "Summarization attempted to call a tool"
    return "Summarization produced no text"


def _add_usage(ledger: Any, key: str, usage: Tree) -> None:
    """Pi ``recordUsage`` into ``pi.usage.models``, field by field."""
    models = ledger["models"]
    if key not in models:
        models[key] = usage
        return
    total = models[key]
    for field, value in usage.items():
        if field == "cost":
            for component, amount in value.items():
                total["cost"][component] += amount
        else:
            total[field] = total.get(field, 0) + value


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

    async def _end(
        self, runtime: TaskRuntime, outcome: Tree, failure: str | None
    ) -> None:
        async def commit(tx: TaskTx, _current: Tree) -> Tree:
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

    async def select(
        self, record: Tree, runtime: TaskRuntime, context: TaskContext
    ) -> None:
        if record["state"]["checkpoint"] != {"phase": "select"}:
            _fail()
        spec = self.spec
        if spec is None:
            await self._no_model(runtime, None)
            return
        policy = compaction_policy(self.settings(), spec.provider_name, spec.model_id)
        view = await runtime.context(runtime.conversation_id)
        cut = select_cut(view, policy.keep_recent_tokens)
        if cut is None:
            # Pi ``complete``: nothing to compact.
            await self._end(runtime, {"status": "completed", "result": {}}, None)
            return
        first_kept = view.entries[cut].id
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
                thinking=self.thinking,
                options=self.options,
                pricing=self.pricing,
                json_client=self.http_client is not None,
                material_id=material,
            )
        )
        checkpoint = {
            "phase": "summarize",
            "attempt": 1,
            "model": {"provider": spec.provider_name, "modelId": spec.model_id},
            "maxTokens": summary_max_tokens(policy, spec.max_tokens),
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
        request = _request(record)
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
            summarized_messages(view, cut), record["input"].get("instructions")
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
        outcome, buffered = await execute_provider(provider, outgoing, context)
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
        await self._classify(runtime, record, request, assistant)

    async def _classify(
        self,
        runtime: TaskRuntime,
        record: Tree,
        request: Tree,
        assistant: AgentAssistantMessage,
    ) -> None:
        summary = _summary(assistant)
        entry: Tree | None = None
        failure = None if summary is not None else _summary_failure(assistant)
        if summary is not None:
            try:
                entry = summary_entry(
                    request["firstKept"], summary, record["input"]["reason"]
                )
            except ValueError:
                failure = "Summarization produced a summary longer than a message"
        usage = None if assistant.usage is None else _usage_tree(assistant.usage)
        key = f"{assistant.provider}/{assistant.model}"

        async def classify(tx: TaskTx, current: Tree) -> Tree:
            # The classifying commit (Pi: one commit records the spend and
            # places or fails), so a cut before it resends, after it nothing.
            if current["state"] != record["state"]:
                _fail()
            cid = runtime.conversation_id
            if usage is not None:
                _add_usage(await tx.doc(USAGE_DOC), key, usage)
            live = await tx.doc(LIVE)
            if entry is None:
                assert failure is not None
                fail_compaction_status(live, runtime.task_id, failure)
                return {
                    "status": "terminal",
                    "outcome": {
                        "status": "failed",
                        "error": {
                            "message": failure,
                            "detail": {"reason": "model_error"},
                        },
                    },
                }
            remove_compaction_status(live, runtime.task_id)
            live.pop("compactionFailure", None)
            submission = await admit_summary(tx._tx, cid, runtime.task_id, entry)
            return {
                "status": "terminal",
                "outcome": {
                    "status": "completed",
                    "result": {"submissionId": submission},
                },
            }

        await runtime.commit(classify)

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
) -> Task[Any, Any, Any]:
    """The ``pi.compaction`` definition over the generation's construction.

    It summarizes with ``spec``, the model a native generation is bound to
    (native has no per-conversation model getter, see ``generation_agent``);
    without one every compaction fails ``no_model``. ``settings`` (a value
    or a getter) supplies the ``compaction`` policy, read at selection.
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
        current_settings(settings),
    )
    return define_task(
        COMPACTION_NAME,
        COMPACTION_VERSION,
        _initial,
        {"select": _safe(driver.select), "summarize": _safe(driver.summarize)},
        _safe(driver.abort),
    )
