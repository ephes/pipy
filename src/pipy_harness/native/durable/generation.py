"""Native generation and attempt recovery on the existing Session line.

Adapted from Pi durable harness/{generation,provider,usage}.ts at
2ec55d808d455b1a64a2bf7888198207a096120a, MIT Copyright (c) 2025
Mario Zechner; see UPSTREAM-LICENSE.txt. Tool execution is DE08, public product
projection DE09–12, retries DE17 and committed partial streaming DE26.
"""

from __future__ import annotations

import asyncio
import math
import threading
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any, NoReturn, cast
from uuid import uuid4

from pipy_harness.native.agent.assistant_blocks import (
    agent_blocks,
    assistant_message,
    failed_provider_blocks,
    stopped_assistant,
)
from pipy_harness.native.agent.content import (
    TextContent,
    ThinkingContent,
)
from pipy_harness.native.agent.loop_policy import (
    AgentProviderStatusAction,
    normalize_provider_status,
)
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentMessage,
    AgentMessageUsage,
    AgentStopReason,
    AgentSystemMessage,
    AgentToolDeclaration,
    AgentToolResultMessage,
    AgentTranscriptMessage,
    AgentUserMessage,
    provider_replay_messages,
    with_user_images_blocked,
    without_blocked_images,
    without_unsupported_images,
)
from pipy_harness.native.agent.provider_result_validation import (
    validate_provider_result,
)
from pipy_harness.native.agent.provider_retry import is_managed_retry_eligible
from pipy_harness.native.agent.provider_turn import ProviderTurnOutcome
from pipy_harness.native.agent.request import (
    AgentProviderRequestSnapshot,
    snapshot_provider_request,
)
from pipy_harness.native.agent.results import AgentCancellationReason
from pipy_harness.native.agent.system_messages import (
    current_system_message,
    current_tools,
    system_message_text,
    tool_declaration,
)
from pipy_harness.native.agent.usage import (
    AgentProviderUsageSample,
    AgentTokenPricing,
    message_usage,
)
from pipy_harness.native.auth_store import ProviderAuthRequestConfig
from pipy_harness.native.catalog import NativeModelSpec
from pipy_harness.native.client_identity import (
    HARNESS_IDENTITY,
    ClientIdentity,
    merge_client_identity,
    validate_client_identity,
)
from pipy_harness.native.http import JsonHTTPClient
from pipy_harness.native.models import ProviderRequest, ProviderSystemMessage
from pipy_harness.native.provider import ProviderPort
from pipy_harness.native.provider_construction import ConstructionOptions
from pipy_harness.native.providers.mistral_wire import MISTRAL_CONVERSATIONS_API
from pipy_harness.status import HarnessStatus

from . import generation_run_end as run_end
from .canonical_codec import decode_canonical, encode_canonical
from .catalog_rebinding import under
from .checkpoint_codec import CanonicalCheckpoint, decode_checkpoint, encode_checkpoint
from .codec import OwnedJson
from .context import (
    EMPTY_VIEW,
    ContextBounds,
    ContextError,
    ContextView,
    RunCut,
    derive_context,
    run_range,
)
from .documents import Doc, define_doc
from .execution_support import ExecutionSupport
from .generation_agent import (
    AgentSource,
    agent_state,
    append_system_entries,
    phase_snapshot,
    prepare_agent,
    project_history,
    system_drafts,
)
from .generation_backoff import (
    DEFAULT_RETRY,
    GenerationAttempt,
    GenerationRetry,
    Phase,
    classify_attempt,
)
from .generation_hooks import before_provider_request
from .generation_run_end import RUN_END_PHASES, hold_run
from .generation_tasks import (
    GENERATION_NAME,
    GENERATION_VERSION,
    frame_version,
    migrate_generation,
)
from .generation_transport import (
    DeferredProvider,
    DeferredResponse,
    execute_provider,
    owned_call,
)
from .generation_yield import answer_hooks, continue_run, take_continuation
from .hooks import HookRunner, UnadaptedHook, phase_hooks
from .input_references import referenced, run_references
from .legacy_import import legacy_summary
from .provider_checkpoint import (
    PreparedProviderSettings,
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
from .records import EntryRecord
from .recovery_catalog import HEADER, RecoveryCatalog
from .restart_policy import cut_off_count
from .round_settlement import (
    apply_controls,
    prepare_settlement,
    round_agent,
    round_controls,
    settle_round,
    settlement_boundaries,
)
from .scheduler import InvocationEnded, TaskContext, TaskRuntime, TaskSignal, TaskTx
from .session import SessionClosedError
from .session_core import DEFERRED
from .tasks import Task, define_task
from .tool_rounds import (
    RoundMode,
    admit_round,
    ended_result,
    round_mode,
    start_next,
    unstarted_result,
)
from .usage_ledger import USAGE_DOC as USAGE_DOC
from .usage_ledger import add_usage, usage_tree

Tree = dict[str, Any]
PROVIDER_DOC: Doc[Tree] = define_doc(
    "pi.provider",
    1,
    "conversation",
    lambda: {"sessionId": None},
    "latest",
    "initial",
    checkpoint_when=lambda _value, _ops, _info: False,
)
RECEIPT_DOC: Doc[Tree] = define_doc(
    "pi.generation.receipt",
    1,
    "task",
    dict,
    checkpoint_when=lambda _value, _ops, _info: False,
)
PARTIAL_DOC: Doc[Tree] = define_doc(
    "pi.generation.partial",
    1,
    "task",
    lambda: {"blocks": []},
    checkpoint_when=lambda _value, _ops, _info: False,
    # Streamed progress: held in memory and stored later (DE26, bridge U20).
    deferrable=True,
)
ROUND_DOC: Doc[Tree] = define_doc(
    "pi.generation.round",
    1,
    "task",
    dict,
    checkpoint_when=lambda _value, _ops, _info: False,
)


class GenerationError(ValueError):
    """Payload-free failure safe for the scheduler's persisted fault."""


def _fail() -> NoReturn:
    raise GenerationError("Durable generation is incompatible") from None


def message_entry(message: AgentTranscriptMessage) -> Tree:
    """Canonical model entry for one transcript message (Pi entry kinds)."""
    kinds = {
        AgentUserMessage: "pi.user",
        AgentAssistantMessage: "pi.assistant",
        AgentToolResultMessage: "pi.tool-result",
        AgentSystemMessage: "pi.system",
    }
    if type(message) not in kinds:
        _fail()
    return {"kind": kinds[type(message)], "model": [encode_canonical(message)]}


def _frame(
    phase: str,
    role: str,
    identity: object,
    payload: object,
    settings: PreparedProviderSettings | None = None,
) -> CanonicalCheckpoint:
    return encode_checkpoint(
        name=GENERATION_NAME,
        version=GENERATION_VERSION,
        phase=phase,
        role=role,
        identity=identity,
        payload=payload,
        settings=settings,
    )


def _read(record: Tree, phase: str, role: str) -> CanonicalCheckpoint:
    checkpoint = record["state"]["checkpoint"]
    return decode_checkpoint(
        checkpoint,
        name=GENERATION_NAME,
        # A version 1 frame stays valid after the identity migration (DE22d).
        version=frame_version(checkpoint, record["version"]),
        phase=phase,
        role=role,
    )


def _seed(value: object) -> AgentProviderRequestSnapshot:
    result = decode_canonical(value)
    if type(result) is not AgentProviderRequestSnapshot:
        _fail()
    return result


def _current(current: Tree, frame: CanonicalCheckpoint) -> None:
    if OwnedJson(current["state"]["checkpoint"]) != OwnedJson(frame.to_tree()):
        _fail()


def _initial(value: object) -> Tree:
    _seed(value)
    return _frame(
        "prepare",
        "prepare",
        {"attempt": uuid4().hex, "request": uuid4().hex, "cutoff": 0},
        None,
    ).to_tree()


def _history(
    entries: tuple[EntryRecord, ...],
    head: EntryRecord | None,
    rounds: dict[int, list[int]] | None = None,
    cut: RunCut | None = None,
    references: Mapping[int, tuple[str, str]] | None = None,
) -> tuple[
    tuple[AgentMessage, ...], tuple[ProviderSystemMessage, ...], int, ContextView
]:
    """The request history derived from the committed context (DE20c).

    The newest entry is the cutoff; the newest head marker (DE19b boundary
    heads included) fixes the range, and a tool result whose call lies before
    that range is dropped (Pi ``orderToolResults``). System messages become
    request anchors before the history message they precede. Anything a provider would
    reject (an undecodable message, a malformed range, duplicate call IDs in
    one assistant message, a result whose tool differs from its call) fails
    here, before the provider. An empty history (a continue before any input)
    is left to :func:`_answerable`. A retry generation's ``cut`` (DE19c)
    limits the derivation to its run: the run's committed placement boundary
    and the retry chain's own later entries. ``references`` (DE44t, by
    entry) send an input's ``@path`` excerpt text in the request only."""

    try:
        if cut is not None:
            bounds, scanned = run_range(entries, cut)
        else:
            ascending = sorted(entries, key=lambda entry: entry.id)
            if not ascending:
                return (), (), 0, EMPTY_VIEW
            start = None if head is None else head.to_tree().get("head")
            bounds = ContextBounds(head, ascending[-1].id)
            scanned = tuple(
                entry
                for entry in ascending
                if start is None or (type(start) is int and entry.id >= start)
            )
        view = derive_context(bounds, scanned, rounds)
    except ContextError:
        _fail()
    cutoff = bounds.tail
    sent = referenced(view, references or {})
    history: list[AgentMessage] = []
    anchors: list[ProviderSystemMessage] = []
    for message in view.messages:
        if type(message) is AgentSystemMessage:
            anchors.append(ProviderSystemMessage(len(history), message))
        else:
            history.append(cast(AgentMessage, sent.get(id(message), message)))
    _correlations(history)
    return tuple(history), tuple(anchors), cutoff, view


async def _run_cut(
    tx: TaskTx, current: Tree, entries: tuple[EntryRecord, ...]
) -> RunCut | None:
    """A linked retry generation's view of its run (DE19c), else ``None``.

    The link names the run's committed placement boundary and the retry
    chain; entries after the boundary count when a chain generation or one
    of its tool tasks appended them.
    """
    from .submissions import retry_link

    link = await retry_link(tx._tx, current["conversationId"], current["id"])
    if link is None:
        return None
    chain = frozenset(link["chain"])
    owners = set(chain)
    for entry in entries:
        by = entry.to_tree().get("byTaskId")
        if entry.id <= link["boundary"] or type(by) is not int or by in owners:
            continue
        row = await tx._tx.task(by)
        if row is not None and row.to_tree().get("owner") in chain:
            owners.add(by)
    return RunCut(link["boundary"], frozenset(owners))


def _correlations(history: list[AgentMessage]) -> None:
    """Each call's own result follows it, as ``order_tool_results`` placed it."""

    index = 0
    while index < len(history):
        message = history[index]
        index += 1
        if type(message) is not AgentAssistantMessage or not message.tool_calls:
            continue
        calls = message.tool_calls
        if len({call.provider_correlation_id for call in calls}) != len(calls):
            _fail()
        for call in calls:
            result = history[index] if index < len(history) else None
            index += 1
            if (
                type(result) is not AgentToolResultMessage
                or result.provider_correlation_id != call.provider_correlation_id
                or result.tool_name != call.tool_name
            ):
                _fail()


def _authorized_tools(
    request: ProviderRequest,
    anchors: tuple[ProviderSystemMessage, ...],
    historical: tuple[AgentToolDeclaration, ...] = (),
) -> None:
    """System-message tools a provider may see must be the authorized ones.

    Hidden and undeclared names are filtered by every provider projection.
    Every other declaration in an anchor must equal the authorized
    declaration of that name, or, when a later anchor removes it, one an
    earlier binding of the store authorized (``historical``, DE44p: Pi
    ``planTools`` after a catalog change; Anthropic's native tool changes
    send it as written). No anchor may
    declare a name twice (a leading anchor's additions are sent as
    written), and the final replay must offer exactly the authorized tools
    in order.
    """

    # The names every provider projection filters out of declarations.
    hidden = {*request.hidden_tool_names, *request.undeclared_tool_names}
    authorized = {
        tool.name: tool_declaration(tool)
        for tool in request.available_tools
        if tool.name not in hidden
    }
    messages = tuple(anchor.message for anchor in anchors)
    for index, message in enumerate(messages):
        visible = [tool for tool in message.tools_added if tool.name not in hidden]
        if len({tool.name for tool in visible}) != len(visible):
            _fail()
        removed = {
            name for later in messages[index + 1 :] for name in later.tools_removed
        }
        for tool in visible:
            if authorized.get(tool.name) != tool and not (
                tool.name in removed and tool in historical
            ):
                _fail()
    final = tuple(tool for tool in current_tools(messages) if tool.name not in hidden)
    if final != tuple(authorized.values()):
        _fail()


def _with_system(
    request: ProviderRequest,
    history: tuple[AgentMessage, ...],
    anchors: tuple[ProviderSystemMessage, ...],
    initial: ProviderRequest,
    suffix: str = "",
    historical: tuple[AgentToolDeclaration, ...] = (),
) -> ProviderRequest:
    """Prompt state from this prepare's context, never from an earlier round.

    With system messages in context, their replay is the prompt, they are
    anchored in ``history`` and their tools must be authorized
    (:func:`_authorized_tools`). Without them, the task's original seed
    prompt state stands (a later round's seed is the previous request, whose
    anchors came from an earlier context); its anchors must still fit
    ``history`` and are checked against this request's authorized tools like
    transcript anchors (DE21). ``suffix`` is the compaction summary of an
    active imported history (DE41), appended as the ordinary loop does. A
    user message's images ride in ``history`` itself (DE44o, as Pi).
    """

    if anchors:
        _authorized_tools(request, anchors, historical)
        replay = current_system_message(anchor.message for anchor in anchors)
        assert replay is not None
        prompt = system_message_text(replay)
    else:
        prompt, anchors = initial.system_prompt, initial.system_messages
        if anchors:
            _authorized_tools(request, anchors, historical)
    if any(anchor.position > len(history) for anchor in anchors):
        _fail()
    return replace(
        request,
        system_prompt=prompt + suffix,
        messages=history,
        system_messages=anchors,
    )


def context_request(
    request: ProviderRequest,
    entries: tuple[EntryRecord, ...],
    rounds: dict[int, list[int]] | None = None,
    historical: tuple[AgentToolDeclaration, ...] = (),
) -> ProviderRequest:
    """The request prepare sends for ``entries`` and seed ``request``.

    The same derivation, checks and prompt state as a first-round prepare
    without an agent source, run over records that are not stored
    (``rounds``: the conversation's tool-round index). DE41 uses it to
    prove a seed of imported history before committing it, DE44q to prove
    a child's copied context; ``historical`` are the declarations earlier
    bindings authorized (:func:`_authorized_tools`). Raises
    :class:`GenerationError` where prepare would fault.
    """

    ascending = sorted(entries, key=lambda entry: entry.id)
    head = next((e for e in reversed(ascending) if "head" in e.to_tree()), None)
    history, anchors, _cutoff, view = _history(tuple(ascending), head, rounds)
    if not _answerable(history):
        _fail()
    return _with_system(
        request, history, anchors, request, legacy_summary(view), historical
    )


def check_seed_anchors(request: ProviderRequest) -> None:
    """A seed's own anchors must offer exactly its authorized tools (DE21).

    Product admission runs this on a request template, so a template that
    would fault at its first generation is refused when it is created.
    """

    if request.system_messages:
        _authorized_tools(request, request.system_messages)


RENDER_ATTEMPTS = 3


def _moved(before: ContextView, after: ContextView) -> bool:
    """Whether a commit changed the context a render was based on."""
    return (before.head is None) != (after.head is None) or (
        tuple(entry.id for entry in before.entries),
        None if before.head is None else before.head.id,
    ) != (
        tuple(entry.id for entry in after.entries),
        None if after.head is None else after.head.id,
    )


def _answerable(history: tuple[AgentMessage, ...]) -> bool:
    """Pi prepare: the model owes an answer only to a context ending in a user
    message or tool results. Stopped turns are not replayed, so a failed
    answer leaves its input owed (Pi 1.5 U38)."""
    replayed = provider_replay_messages(history)
    return bool(replayed) and type(replayed[-1]) in (
        AgentUserMessage,
        AgentToolResultMessage,
    )


NOTHING_TO_ANSWER = "The conversation has nothing to answer"
CONTEXT_CHANGED = "The conversation changed while the agent's sections rendered"


async def _provider_session(tx: TaskTx, seed: AgentProviderRequestSnapshot) -> str:
    provider = await tx.doc(PROVIDER_DOC)
    if provider["sessionId"] is None:
        provider["sessionId"] = uuid4().hex
    session_id = provider["sessionId"]
    if type(session_id) is not str or not session_id:
        _fail()
    if seed.request.session_id not in (None, session_id):
        _fail()
    return session_id


async def _context(
    tx: TaskTx,
    initial_seed: AgentProviderRequestSnapshot,
    current: Tree,
    *,
    product: bool,
) -> tuple[
    AgentProviderRequestSnapshot,
    tuple[AgentMessage, ...],
    tuple[ProviderSystemMessage, ...],
    int,
    ContextView,
]:
    """The request seed and the committed context it is sent with.

    Only ``product`` stores have runs, hence retry links and a run cut
    (DE19c).
    """
    from .tool_history import PREPARE_DOC

    next_value = (await tx.doc(PREPARE_DOC)).snapshot().thaw()
    seed = initial_seed if not next_value else _seed(next_value["seed"])
    entries, head, rounds, cut, references = await _context_rows(
        tx, current, product=product
    )
    history, anchors, cutoff, view = _history(entries, head, rounds, cut, references)
    return seed, history, anchors, cutoff, view


async def _context_rows(
    tx: TaskTx, current: Tree, *, product: bool
) -> tuple[
    tuple[EntryRecord, ...],
    EntryRecord | None,
    dict[int, list[int]],
    RunCut | None,
    dict[int, tuple[str, str]],
]:
    """Entries, head, round index, retry run cut, input references (DE44t)."""
    from .tool_history import ORDER_DOC, ordered_entries

    order = (await tx.doc(ORDER_DOC)).snapshot().thaw()
    entries = await tx.entries()
    ordered_entries(entries, order)  # refuses a malformed round index
    if product and "verification" in (await tx.doc(HEADER)).snapshot().thaw():
        from .storage import Storage
        from .verified_settlement import check_visible_results

        check_visible_results(cast(Storage, tx._tx._core._storage), entries)
    rounds = {int(key): ids for key, ids in order["rounds"].items()}
    head = await tx._tx.latest_head_marker(tx._conversation_id)
    cut = await _run_cut(tx, current, tuple(entries)) if product else None
    references = (
        await run_references(tx._tx, current["conversationId"], current["id"])
        if product
        else {}
    )
    return tuple(entries), head, rounds, cut, references


def _assistant(
    outcome: ProviderTurnOutcome,
    snapshot: AgentProviderRequestSnapshot,
    pricing: AgentTokenPricing | None,
    streamed: tuple[TextContent | ThinkingContent, ...],
    requested: str | None = None,
) -> AgentAssistantMessage:
    """The answer to store; a provider result records the ``requested``
    thinking level, as Pi's ``classify`` does (U50). A converted partial
    keeps none, like Pi's ``convertPartial``."""
    result = outcome.result
    if result is None:
        return stopped_assistant(
            agent_blocks(outcome.partial.content_blocks)
            if outcome.partial
            else streamed,
            AgentStopReason.ABORTED,
            usage=AgentMessageUsage(),
            request=snapshot.request,
            provider_thinking_level=(
                outcome.partial.provider_thinking_level if outcome.partial else None
            ),
        )
    validate_provider_result(result, snapshot)
    usage = message_usage(AgentProviderUsageSample.from_mapping(result.usage), pricing)
    status = normalize_provider_status(
        result, provider_name=snapshot.request.provider_name
    )
    if status.action is AgentProviderStatusAction.SUCCEEDED:
        message = assistant_message(result, usage, snapshot.request, streamed)
    else:
        assert status.failure is not None
        message = stopped_assistant(
            failed_provider_blocks(result, streamed),
            AgentStopReason.ERROR,
            status.failure.message.value,
            usage=usage,
            request=snapshot.request,
            provider_thinking_level=result.provider_thinking_level,
        )
    if requested is None:
        return message
    return replace(message, thinking_level=requested)


def receipt_answer(
    assistant: AgentAssistantMessage, codec_version: int, requested: str | None
) -> AgentAssistantMessage:
    """A receipt's answer as it settles: one saved before answers recorded
    the requested thinking level (arena v1-v3, U50) gains ``requested``, the
    level an answer built from its outcome records (none without a provider
    result)."""
    if codec_version < 4 and assistant.thinking_level is None and requested:
        return replace(assistant, thinking_level=requested)
    return assistant


def _validate_receipt(
    frame: CanonicalCheckpoint,
    outcome: ProviderTurnOutcome,
    snapshot: AgentProviderRequestSnapshot,
    assistant: AgentAssistantMessage,
    codec_version: int,
) -> AgentAssistantMessage:
    """The receipt's answer as it settles (:func:`receipt_answer`), checked
    against the outcome it was built from."""
    saved = frame.settings
    assert saved is not None
    settings = saved.to_tree()
    _outcome_api(outcome, saved)
    if (snapshot.request.provider_name, snapshot.request.model_id) != (
        settings["provider"],
        settings["model"],
    ):
        _fail()
    buffered = tuple(
        block
        for block in assistant.ordered_content()
        if type(block) in (TextContent, ThinkingContent)
    )
    expected = _assistant(
        outcome,
        snapshot,
        saved.pricing,
        cast(tuple[TextContent | ThinkingContent, ...], buffered),
        saved.thinking,
    )
    # Only an answer from a provider result records the level.
    assistant = receipt_answer(assistant, codec_version, expected.thinking_level)
    if OwnedJson(encode_canonical(expected)) != OwnedJson(encode_canonical(assistant)):
        _fail()
    return assistant


def _outcome_api(
    outcome: ProviderTurnOutcome, settings: PreparedProviderSettings
) -> None:
    construction_api = settings.to_tree()["api"]
    # The native adapters' replay identities (mistral.py/cloudflare.py); an
    # extension's port answers as the adapter it delegates to (DE44zd).
    replay_api = {
        "mistral": MISTRAL_CONVERSATIONS_API,
        "cloudflare-workers-ai": "openai-completions",
        "extension-provider": None if outcome.result is None else outcome.result.api,
    }.get(construction_api, construction_api)
    if outcome.result is not None and outcome.result.api not in (None, replay_api):
        _fail()


def _record_usage(
    ledger: Any, request_id: str, entry_id: int, assistant: AgentAssistantMessage
) -> None:
    if request_id in ledger["settlements"]:
        _fail()
    if assistant.usage is None:
        _fail()
    key = f"{assistant.provider}/{assistant.model}"
    add_usage(ledger, key, usage_tree(assistant.usage))
    ledger["settlements"][request_id] = entry_id


def _continuation(
    frame: CanonicalCheckpoint, phase: str, attempt: GenerationAttempt
) -> Tree:
    return {**frame.to_tree(), "phase": phase, "execution": attempt.to_tree()}


def _prepared(
    frame: CanonicalCheckpoint, request: CanonicalCheckpoint, binding: str | None
) -> Tree:
    """The request frame ``prepare`` commits; after a compaction it waited
    for, with ``compacted`` and an overflow's attempt (DE29f2)."""
    if "compacted" in frame.to_tree():
        from .generation_overflow import request_checkpoint

        return request_checkpoint(frame.to_tree(), request.to_tree(), binding)
    if binding is None:
        return request.to_tree()
    return _continuation(request, "request", GenerationAttempt(binding=binding))


async def _transition(
    runtime: TaskRuntime, frame: CanonicalCheckpoint, state: Tree
) -> None:
    def commit(tx: TaskTx, current: Tree) -> Tree:
        _current(current, frame)
        return state

    await runtime.commit(commit)


async def _adopt_handle(
    remote: DeferredProvider,
    provider: ProviderPort,
    response: DeferredResponse,
    frame: CanonicalCheckpoint,
    attempt: GenerationAttempt,
    runtime: TaskRuntime,
) -> None:
    try:
        now = runtime.now()
        until = now + response.poll_after_ms
        if attempt.handle is not None and attempt.until is not None:
            until = max(until, attempt.until + 1)
        waiting = replace(attempt, until=until, handle=response.handle)
        await _transition(
            runtime,
            frame,
            {
                "status": "sleeping",
                "until": until,
                "checkpoint": _continuation(frame, "poll", waiting),
            },
        )
    except (InvocationEnded, SessionClosedError):
        # The mark/close won before adoption. The next owner can only
        # clean up the old handle. Retire a newly returned job here.
        if response.handle != attempt.handle:
            try:
                await remote.cancel(
                    provider, response.handle, TaskContext(TaskSignal())
                )
            except (Exception, asyncio.CancelledError) as error:  # noqa: BLE001 - reported
                _cancel_failed(runtime, error)
        raise


def _cancel_failed(runtime: TaskRuntime, error: BaseException) -> None:
    """Pi ``cancelDeferred``: a provider cancellation that failed is a
    ``host_error`` about ``models`` with the task and the error it raised."""
    from .reports import ReportFrom
    from .scheduler_reports import runtime_report

    from_ = ReportFrom("host", callback="models")
    runtime_report(runtime._scheduler, runtime._invocation, error, from_)


async def _sleep_if_early(
    frame: CanonicalCheckpoint, attempt: GenerationAttempt, runtime: TaskRuntime
) -> bool:
    if attempt.until is None or runtime.now() >= attempt.until:
        return False
    await _transition(
        runtime,
        frame,
        {"status": "sleeping", "until": attempt.until, "checkpoint": frame.to_tree()},
    )
    return True


def _attempt_entry(
    frame: CanonicalCheckpoint,
    outcome: ProviderTurnOutcome,
    assistant: AgentAssistantMessage,
) -> Tree:
    # Each non-final assistant has its own receipt and settlement key. A clean
    # close can leave several partials on the same logical attempt.
    identity = frame.identity
    receipt = _frame("settle", "provider_outcome", identity, outcome, frame.settings)
    draft = message_entry(assistant)
    draft["data"] = {
        "request": frame.to_tree()["payload"],
        "receipt": receipt.to_tree(),
        "intermediate": True,
    }
    return draft


async def _append_attempt(
    tx: TaskTx,
    frame: CanonicalCheckpoint,
    draft: Tree,
    assistant: AgentAssistantMessage,
) -> None:
    entry = await tx.append_entry(draft)
    _record_usage(
        await tx.doc(USAGE_DOC),
        f"{frame.identity['request']}:attempt-entry:{entry.id}",
        entry.id,
        assistant,
    )


def partial_blocks(blocks: list[Tree]) -> list[tuple[str, str]]:
    """A stored or held partial's content blocks: adjacent ones of a kind joined."""
    runs: list[tuple[str, list[str]]] = []
    for block in blocks:
        kind, text = block["kind"], block["text"]
        if runs and runs[-1][0] == kind:
            runs[-1][1].append(text)
        else:
            runs.append((kind, [text]))
    # Each run is joined once, so a long run converts in linear time.
    return [(kind, "".join(texts)) for kind, texts in runs]


async def _convert_partial(tx: TaskTx, frame: CanonicalCheckpoint) -> None:
    document = await tx.doc(PARTIAL_DOC)
    blocks = document["blocks"].snapshot().thaw()
    if not blocks:
        return
    outcome = ProviderTurnOutcome(
        cancellation_reason=AgentCancellationReason.PROVIDER_CANCELLED
    )
    streamed = tuple(
        TextContent(text) if kind == "text" else ThinkingContent(text)
        for kind, text in partial_blocks(blocks)
    )
    snapshot = cast(AgentProviderRequestSnapshot, frame.payload)
    assistant = _assistant(outcome, snapshot, None, streamed)
    await _append_attempt(
        tx, frame, _attempt_entry(frame, outcome, assistant), assistant
    )
    document["blocks"] = []


# A partial block's size past which new text starts another block.
PARTIAL_BLOCK_CHARS = 4096
# Pi ``settings.progress.partialIntervalMs``.
DEFAULT_PARTIAL_INTERVAL_MS = 100.0


class _PartialThrottle:
    """Pi 1.5 ``streamResponse``: deferred partial commits, throttled.

    The provider thread appends what text and thinking grew by. At most every
    ``interval`` ms, with one commit in flight, the phase loop commits the
    appends since the last commit into ``PARTIAL_DOC``, deferred
    (``DEFERRED``), so their cost follows the new text. ``stop()`` ends the
    throttle and awaits the commit in flight, so no stale partial lands after
    the outcome; appends not committed by then are dropped, as in Pi. A
    failed commit stops the throttle without failing the attempt.
    """

    def __init__(
        self,
        runtime: TaskRuntime,
        frame: CanonicalCheckpoint,
        interval_ms: float,
    ) -> None:
        self._loop = asyncio.get_running_loop()
        self._runtime = runtime
        self._frame = frame
        self._interval = interval_ms / 1000
        self._lock = threading.Lock()
        self._pending: list[list[str]] = []
        self._timer: asyncio.TimerHandle | None = None
        self._inflight: asyncio.Task[None] | None = None
        self._stopped = False
        self.error: BaseException | None = None

    def observe(self, kind: str, delta: str) -> None:
        """Provider thread: record a delta and wake the throttle; never waits."""
        with self._lock:
            if self._stopped:
                return
            if self._pending and self._pending[-1][0] == kind:
                self._pending[-1][1] += delta
            else:
                self._pending.append([kind, delta])
        try:
            self._loop.call_soon_threadsafe(self._arm)
        except RuntimeError:
            pass  # the phase loop is gone; its close stores what is held

    def _arm(self) -> None:
        if self._stopped or self._timer is not None or self._inflight is not None:
            return
        self._timer = self._loop.call_later(self._interval, self._flush)

    def _flush(self) -> None:
        self._timer = None
        with self._lock:
            taken, self._pending = self._pending, []
        if not taken or self._stopped:
            return
        task = self._loop.create_task(self._commit(taken))
        self._inflight = task
        task.add_done_callback(self._done)

    async def _commit(self, taken: list[list[str]]) -> None:
        frame = self._frame

        async def append(tx: TaskTx, current: Tree) -> None:
            _current(current, frame)
            blocks = (await tx.doc(PARTIAL_DOC))["blocks"]
            for kind, delta in taken:
                # Appending re-reads the last block's text: cap it, so a
                # commit's cost follows the new text (U58). Conversion joins
                # adjacent blocks of one kind.
                last = blocks[-1] if blocks else None
                if (
                    last is not None
                    and last["kind"] == kind
                    and len(last["text"]) < PARTIAL_BLOCK_CHARS
                ):
                    last["text"] += delta
                else:
                    blocks.append({"kind": kind, "text": delta})

        try:
            await self._runtime.commit(append, persistence=DEFERRED)
        except BaseException:
            with self._lock:
                self._pending[:0] = taken
            raise

    def _done(self, task: asyncio.Task[None]) -> None:
        self._inflight = None
        if not task.cancelled() and task.exception() is not None:
            self.error = self.error or task.exception()
            self._stopped = True
            return
        with self._lock:
            more = bool(self._pending)
        if more:
            self._arm()

    async def stop(self) -> None:
        with self._lock:
            self._stopped = True
            self._pending = []
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        inflight = self._inflight
        if inflight is not None:
            await asyncio.wait([inflight])


@dataclass(frozen=True, slots=True, repr=False)
class _Generation:
    spec: NativeModelSpec
    auth_path: Path
    env: dict[str, str]
    runtime_api_key: str | None
    config: ProviderAuthRequestConfig | None
    thinking: str | None
    options: ConstructionOptions
    pricing: AgentTokenPricing | None
    http_client: JsonHTTPClient | None
    identity: ClientIdentity | None
    retry_policy: GenerationRetry
    deferred: DeferredProvider | None
    deferred_binding: str | None
    catalog: RecoveryCatalog | None = None
    # Host queue settings, read when a boundary is decided (Pi settings).
    queue_modes: tuple[str, str] = ("one-at-a-time", "one-at-a-time")
    # Pi HarnessSettings.afterFailedRun, read when a failed run ends.
    after_failed_run: str = "keep"
    partial_interval_ms: float = DEFAULT_PARTIAL_INTERVAL_MS
    # DE21c: the conversation's agent shapes the prompt and offered tools;
    # DE23b: read through the agent source of the scheduler that runs it.
    agent: bool = False
    # Pi ``images.blockImages``: no image reaches the provider. A getter
    # (the host's settings) is read once per dispatch and per deferred poll,
    # as the ordinary loop reads the setting per request.
    block_images: bool | Callable[[], bool] = False
    # DE43c5: the product's stored thinking level and auto-retry switch, read
    # at prepare and when a failed attempt is charged; ``None``: the host's.
    thinking_source: Callable[[], str | None] | None = None
    retry_source: Callable[[], bool | None] | None = None

    async def _images_blocked(
        self,
        frame: CanonicalCheckpoint,
        attempt: GenerationAttempt,
        runtime: TaskRuntime,
        context: TaskContext,
    ) -> bool:
        """The setting for this dispatch or poll; a failing or non-bool
        getter faults it as incompatible before anything is sent, after
        cancelling an outstanding deferred job."""

        if type(self.block_images) is bool:
            return self.block_images
        try:
            value = self.block_images()
            if type(value) is not bool:
                _fail()
        except Exception:
            # A poll's failed read still owns its remote job: cancel it first.
            await self._cancel(frame, attempt, runtime, context)
            raise
        return value

    def _thinking(self) -> str | None:
        stored = None if self.thinking_source is None else self.thinking_source()
        return self.thinking if stored is None else stored

    def _retry_policy(self) -> GenerationRetry:
        stored = None if self.retry_source is None else self.retry_source()
        if stored is None or stored == self.retry_policy.enabled:
            return self.retry_policy
        return replace(self.retry_policy, enabled=stored)

    def _blocked(self, request: ProviderRequest, blocked: bool) -> ProviderRequest:
        """With images blocked, the request the hooks see (Pi
        ``convertToLlmWithBlockImages``): each tool result image and each user
        message's images become a placeholder, and a seed's ``attachments`` a
        line of the latest user message."""

        if not blocked:
            return request
        messages, user_prompt = without_blocked_images(request.messages), None
        if request.attachments:
            messages, user_prompt = with_user_images_blocked(
                messages, request.user_prompt
            )
        return replace(
            request,
            messages=messages,
            user_prompt=request.user_prompt if user_prompt is None else user_prompt,
            attachments=(),
        )

    def _for_model(self, request: ProviderRequest) -> ProviderRequest:
        """What a model without image input is sent (Pi ``transformMessages``):
        placeholders for tool result and user images. A seed's ``attachments``
        are still sent, as the ordinary loop sends ``@image`` ones."""

        if "image" in self.spec.input:
            return request
        return replace(request, messages=without_unsupported_images(request.messages))

    async def _run_of(self, tx: TaskTx, current: Tree) -> bool:
        """Whether this generation controls the conversation's latest run:
        the product's, or a child run outside the product conversation (DE31c)."""
        from .conversation_inputs import child_run

        if await child_run(tx._tx, current):
            return True
        if self.catalog is None:
            return False
        binding = await tx.doc(HEADER)
        return bool(binding.get("latest_generation") == current["id"])

    async def _failure(self, tx: TaskTx, current: Tree, *, policy: bool = True) -> Any:
        """Read the run this generation controls before the first table write.

        ``policy`` applies afterFailedRun; an abort or fault leaves the queue.
        """
        from .submissions import after_failed_run, prepare_failure

        return await prepare_failure(
            tx._tx,
            current["conversationId"],
            current["id"],
            policy=after_failed_run(self.after_failed_run) if policy else None,
            modes=self.queue_modes if self._consumes_inbox() else None,
        )

    def _consumes_inbox(self) -> bool:
        """Boundaries need the saved tool catalog unchanged.

        A recovery resume under a narrowed catalog must not seed a successor
        with the saved tools; its run leaves the inbox for a later boundary.
        A generation without a product catalog keeps none: it consumes the
        inbox of a run it controls, a child run (DE31c).
        """
        return self.catalog is None or self.catalog.unchanged

    def _source(self, runtime: TaskRuntime) -> AgentSource | None:
        """The agent source of the scheduler running this generation, which
        reads one (DE23b): one source per scheduler, as Pi's Harness has one
        registry, so the generation and its tool tasks never disagree."""
        if not self.agent:
            return None
        source = runtime._scheduler._agent
        if source is None:
            raise UnadaptedHook(
                "The generation reads an agent source the scheduler is not bound to"
            )
        return source

    async def prepare(
        self, record: Tree, runtime: TaskRuntime, context: TaskContext
    ) -> None:
        frame = _read(record, "prepare", "prepare")
        ended, blocking = await self._thresholds(record, runtime, frame)
        if ended:
            return
        source = self._source(runtime)
        initial_seed = _seed(record["input"])
        chosen: list[Any] = []
        historical: list[AgentToolDeclaration] = []
        # The registry snapshot of this phase, taken once at its start (Pi).
        registry = None if source is None else phase_snapshot(source, runtime)
        # Without an agent, the blocking threshold is checked in capture.
        seed_blocking = blocking if registry is None else None

        async def capture(tx: TaskTx, current: Tree) -> Tree | None:
            _current(current, frame)
            seed, history, anchors, cutoff, view = await _context(
                tx, initial_seed, current, product=self.catalog is not None
            )
            stop = await self._before_request(
                tx, current, frame, history, view, seed_blocking
            )
            if stop is not None:
                return stop
            session_id = await _provider_session(tx, seed)
            state = await agent_state(tx, source)
            authority, seed, earlier = await self._under_catalog(
                tx, current, (initial_seed, seed), source is not None
            )
            historical.extend(earlier)
            chosen.extend(
                (seed, history, anchors, cutoff, session_id, view, state, authority)
            )
            return None

        await runtime.commit(capture)
        if not chosen:
            return
        seed, history, anchors, cutoff, session_id, view, state, authority = chosen
        request, fallback = seed.request, initial_seed.request
        if registry is not None:
            assert source is not None
            agent_context = await self._agent_context(
                runtime,
                frame,
                authority,
                seed,
                view,
                state,
                (source, registry, blocking),
                context,
            )
            if agent_context is None:
                return
            history, anchors, cutoff, request = agent_context
            # An agent without system messages sends no prompt of the seed's.
            fallback = replace(fallback, system_prompt="", system_messages=())
        snapshot = snapshot_provider_request(
            _with_system(
                replace(request, session_id=session_id),
                history,
                anchors,
                fallback,
                legacy_summary(view),
                tuple(historical),
            ),
            messages=history,
        )
        material = await runtime.memo(
            "pi.generation.material." + frame.identity["request"], uuid4().hex
        )
        if type(material) is not str:
            _fail()
        saved = await owned_call(
            partial(
                prepare_provider_settings,
                snapshot,
                self.spec,
                auth_path=self.auth_path,
                env=self.env,
                runtime_api_key=self.runtime_api_key,
                config=self.config,
                thinking=self._thinking(),
                options=self.options,
                pricing=self.pricing,
                json_client=self.http_client is not None,
                material_id=material,
                # Pi freezes ``settings.stream`` with the request (DE45c-R5).
                stream=None if registry is None else registry.settings.stream,
            )
        )
        request = _frame(
            "request", "request", {**frame.identity, "cutoff": cutoff}, snapshot, saved
        )
        # DE29e: above the background threshold, start a compaction in the
        # commit that ends preparation, unless one is listed then; none
        # after a blocking one (DE29f1).
        background = await _background_compaction(runtime, self.spec, cutoff, frame)

        async def prepared(tx: TaskTx, current: Tree) -> Tree:
            _current(current, frame)
            await _start_background(tx, background)
            checkpoint = _prepared(frame, request, self.deferred_binding)
            return {"status": "running", "checkpoint": checkpoint}

        await runtime.commit(prepared)

    async def _under_catalog(
        self,
        tx: TaskTx,
        current: Tree,
        seeds: tuple[AgentProviderRequestSnapshot, AgentProviderRequestSnapshot],
        agent: bool,
    ) -> tuple[Any, Any, tuple[AgentToolDeclaration, ...]]:
        """The authority, the round's seed and the declarations earlier
        bindings offered, under the product's recovery catalog (DE25c,
        DE44p; ``catalog_rebinding.under``)."""
        if self.catalog is None:
            return *seeds, ()
        header = (await tx.doc(HEADER)).snapshot().thaw()
        cid = current["conversationId"]
        return under(self.catalog, header, cid, seeds, agent)

    async def _agent_context(
        self,
        runtime: TaskRuntime,
        frame: CanonicalCheckpoint,
        initial: AgentProviderRequestSnapshot,
        seed: AgentProviderRequestSnapshot,
        view: ContextView,
        state: Any,
        inputs: tuple[AgentSource, Any, Any],
        context: TaskContext,
    ) -> (
        tuple[
            tuple[AgentMessage, ...],
            tuple[ProviderSystemMessage, ...],
            int,
            ProviderRequest,
        ]
        | None
    ):
        """DE21c: render the agent and append its ``pi.system`` entries;
        ``None`` when the run ended with nothing to answer.

        The plan is made again on the context read in the appending commit,
        so a commit landing after the first read cannot leave it stale.
        """

        source, registry, blocking = inputs
        result: list[Any] = []
        for attempt in range(RENDER_ATTEMPTS):
            prepared = await prepare_agent(
                source,
                registry,
                state,
                view.messages,
                seed,
                initial,
                self.spec,
                lambda: context.signal.cancelled,
                _fail,
                runtime,
            )
            result.clear()
            await runtime.commit(
                partial(
                    self._write_system,
                    frame,
                    view,
                    prepared,
                    attempt == RENDER_ATTEMPTS - 1,
                    result,
                    blocking,
                )
            )
            if not result or result[0] is None:
                # Ended, or waiting for a blocking compaction (DE29f1).
                return None
            if type(result[0]) is ContextView:
                # The context moved while the sections rendered.
                view = result[0]
                continue
            break
        history, anchors, cutoff, prepared = result
        anchors, request = project_history(prepared.request, anchors)
        return history, anchors, cutoff, request

    async def _write_system(
        self,
        frame: CanonicalCheckpoint,
        view: ContextView,
        prepared: Any,
        last: bool,
        result: list[Any],
        blocking: Any,
        tx: TaskTx,
        current: Tree,
    ) -> Tree | None:
        """Append the plan in a commit that reads the context first.

        A reset that leaves nothing to answer ends the run. Any other commit
        since ``view`` was read hands the fresh view back for another render;
        after the last render it ends the generation with a retryable
        failure instead of writing sections rendered on a stale view. The
        planned entries join the history from their returned records, as no
        table read may follow the first write.
        """

        _current(current, frame)
        entries, head, rounds, cut, references = await _context_rows(
            tx, current, product=self.catalog is not None
        )
        fresh_history, _, _, fresh = _history(entries, head, rounds, cut, references)
        if not _answerable(fresh_history):
            return await self._nothing_to_answer(tx, current)
        if _moved(view, fresh):
            if last:
                return await self._context_changed(tx, current)
            result.append(fresh)
            return None
        if blocking is not None:
            # DE29f1: above the blocking threshold nothing is appended.
            planned = system_drafts(fresh, prepared)
            waiting = await _wait_blocking(
                tx, frame, fresh, planned, self.spec, blocking
            )
            if waiting is not None:
                result.append(None)
                return waiting
        appended = await append_system_entries(tx, fresh, prepared)
        # The appended entries carry this generation's task ID, which the
        # retry chain (and so ``cut``) always admits.
        history, anchors, cutoff, _ = _history(
            (*entries, *appended), head, rounds, cut, references
        )
        result.extend((history, anchors, cutoff, prepared))
        return None

    async def _before_request(
        self,
        tx: TaskTx,
        current: Tree,
        frame: CanonicalCheckpoint,
        history: tuple[AgentMessage, ...],
        view: ContextView,
        blocking: Any,
    ) -> Tree | None:
        """In the capture commit: end a run with nothing to answer (as for a
        continue after an answer or in an empty context), or wait for a
        blocking compaction (DE29f1) when ``blocking`` is given."""
        if not _answerable(history):
            return await self._nothing_to_answer(tx, current)
        return await _wait_blocking(tx, frame, view, (), self.spec, blocking)

    async def _thresholds(
        self, record: Tree, runtime: TaskRuntime, frame: CanonicalCheckpoint
    ) -> tuple[bool, Any]:
        """Whether ``prepare`` ended at once (cut off too often, Pi 1.5
        endCutOff), and the blocking threshold's inputs (DE29f1).

        After the blocking compaction this generation waited for, no other
        threshold compaction starts. One that did not complete fails the run
        with ``model_error`` before any request (Pi ``compactionFailure``);
        one that completed, with or without a summary, lets ``prepare`` go
        on."""
        if runtime.cut_off_too_often(record):
            await _end_cut_off(self, record, runtime, frame)
            return True, None
        compacted = frame.to_tree().get("compacted")
        if compacted is None:
            return False, _blocking(runtime, self.spec)
        from .generation_compaction import compaction_failure
        from .generation_overflow import overflow_failure

        [outcome] = await runtime.outcomes([compacted])
        tree = frame.to_tree()
        text = (
            overflow_failure(tree, outcome)
            if "overflow" in tree
            else compaction_failure(outcome)
        )
        if text is None:
            return False, None

        async def failed(tx: TaskTx, current: Tree) -> Tree:
            _current(current, frame)
            ending = await self._failure(tx, current)
            if ending is not None:
                from .submissions import end_failed_run

                await end_failed_run(tx._tx, ending, "model_error", detail=text)
            error = {"message": text, "detail": {"reason": "model_error"}}
            return {
                "status": "terminal",
                "outcome": {"status": "failed", "error": error},
            }

        await runtime.commit(failed)
        return True, None

    async def _nothing_to_answer(self, tx: TaskTx, current: Tree) -> Tree:
        """Pi failNothingToAnswer: end the run before any provider request.

        The run ends through the failed-run path in this commit (Pi
        endFailedRun): its inputs settle ``unanswered``/``nothing_to_answer``,
        ``runFailure`` records it and afterFailedRun keeps, continues or
        withdraws the queued items. Called before any table write.
        """
        ending = await self._failure(tx, current)
        if ending is not None:
            from .submissions import end_failed_run

            await end_failed_run(tx._tx, ending, "nothing_to_answer")
        error = {
            "message": NOTHING_TO_ANSWER,
            "detail": {"reason": "nothing_to_answer"},
        }
        return {"status": "terminal", "outcome": {"status": "failed", "error": error}}

    async def _context_changed(self, tx: TaskTx, current: Tree) -> Tree:
        """End the generation when the context moved during the last render.

        Writing the sections rendered before that commit could overwrite a
        newer section, and rendering until the context settles is unbounded.
        The generation fails (an operator may retry it) and its run ends
        through the failed-run path, as ``nothing_to_answer`` does. Called
        before any table write.
        """
        ending = await self._failure(tx, current)
        if ending is not None:
            from .submissions import end_failed_run

            await end_failed_run(tx._tx, ending, "context_changed")
        error = {
            "message": CONTEXT_CHANGED,
            "detail": {"reason": "context_changed"},
        }
        return {"status": "terminal", "outcome": {"status": "failed", "error": error}}

    async def _provider(self, frame: CanonicalCheckpoint) -> ProviderPort:
        saved = frame.settings
        assert saved is not None
        return await owned_call(
            partial(
                reconstruct_provider,
                saved,
                self.spec,
                auth_path=self.auth_path,
                env=self.env,
                runtime_api_key=self.runtime_api_key,
                config=self.config,
                http_client=self.http_client,
            )
        )

    def _remote(self, attempt: GenerationAttempt) -> DeferredProvider:
        if self.deferred is None or self.deferred_binding != attempt.binding:
            _fail()
        return self.deferred

    async def _cancel(
        self,
        frame: CanonicalCheckpoint,
        attempt: GenerationAttempt,
        runtime: TaskRuntime,
        context: TaskContext,
    ) -> None:
        if attempt.handle is None:
            return
        # Best effort, retryable after a crash. Only the host provider's
        # ``cancel`` is reported as ``models``; a refused binding or
        # checkpoint (reconstruction refuses locally) or a failed check
        # commit is not a host callback.
        try:
            remote = self._remote(attempt)
            provider = await self._provider(frame)
            await runtime.commit(lambda tx, current: _current(current, frame))
        except (Exception, asyncio.CancelledError):  # noqa: BLE001 - best effort
            return
        try:
            await remote.cancel(provider, attempt.handle, context)
        except (Exception, asyncio.CancelledError) as error:  # noqa: BLE001 - best effort
            _cancel_failed(runtime, error)

    async def retry(
        self, record: Tree, runtime: TaskRuntime, context: TaskContext
    ) -> None:
        frame = _read(record, "retry", "request")
        attempt = GenerationAttempt.read(frame.to_tree())
        if (ending := runtime.restart_ending(record)) is not None:
            await self._limit(
                record, frame, attempt, runtime, context, salvage=ending == "salvage"
            )
            return
        assert attempt.until is not None
        now = runtime.now()
        if now < attempt.until:
            await _transition(
                runtime,
                frame,
                {
                    "status": "sleeping",
                    "until": attempt.until,
                    "checkpoint": frame.to_tree(),
                },
            )
            return
        phase = "poll" if attempt.handle is not None else "request"
        checkpoint = _continuation(
            frame,
            phase,
            replace(
                attempt,
                number=attempt.number + 1,
                until=now if attempt.handle is not None else attempt.until,
            ),
        )
        await _transition(
            runtime, frame, {"status": "running", "checkpoint": checkpoint}
        )

    async def _limit(
        self,
        record: Tree,
        frame: CanonicalCheckpoint,
        attempt: GenerationAttempt,
        runtime: TaskRuntime,
        context: TaskContext,
        *,
        salvage: bool,
    ) -> None:
        if salvage:
            await self._cancel(frame, attempt, runtime, context)
        await _end_cut_off(self, record, runtime, frame, salvage=salvage)

    async def _charge(
        self,
        frame: CanonicalCheckpoint,
        phase: Phase,
        attempt: GenerationAttempt,
        runtime: TaskRuntime,
        context: TaskContext,
        failed: tuple[ProviderTurnOutcome, AgentAssistantMessage] | None = None,
    ) -> bool:
        decision = classify_attempt(
            phase,
            "cut_off" if failed is None else "retryable_error",
            now=runtime.now(),
            attempt=attempt.number,
            policy=self._retry_policy(),
        )
        if decision.action == "failed":
            return False  # Settle the completed final error through its usual receipt.
        if decision.action == "interrupted":
            await self._cancel(frame, attempt, runtime, context)

        draft = None if failed is None else _attempt_entry(frame, *failed)
        cause = (
            "the model was answering"
            if phase == "request"
            else "the deferred answer was fetched"
        )
        text = f"The host stopped while {cause}, on attempt {attempt.number}"

        async def charge(tx: TaskTx, current: Tree) -> Tree:
            _current(current, frame)
            ending = await self._failure(tx, current) if decision.at is None else None
            if failed is None:
                await _convert_partial(tx, frame)
            else:
                assert draft is not None
                await _append_attempt(tx, frame, draft, failed[1])
                (await tx.doc(PARTIAL_DOC))["blocks"] = []
            if decision.at is None:
                if ending is not None:
                    from .submissions import end_failed_run

                    await end_failed_run(tx._tx, ending, "interrupted", detail=text)
                from .scheduler_reports import interrupted

                restarts = current.get("restarts")
                interrupted(tx, runtime, text, "interrupted", restarts)
                return {
                    "status": "terminal",
                    "outcome": {
                        "status": "failed",
                        "error": {
                            "message": text,
                            "detail": {"reason": "interrupted"},
                        },
                    },
                }
            next_attempt = replace(
                attempt,
                until=decision.at,
                handle=attempt.handle if decision.action == "retry_poll" else None,
            )
            return {
                "status": "sleeping",
                "until": decision.at,
                "checkpoint": _continuation(frame, "retry", next_attempt),
            }

        await runtime.commit(charge)
        return True

    async def _dispatch(
        self,
        provider: ProviderPort,
        outgoing: ProviderRequest,
        frame: CanonicalCheckpoint,
        attempt: GenerationAttempt,
        runtime: TaskRuntime,
        context: TaskContext,
    ) -> tuple[ProviderTurnOutcome, tuple[TextContent | ThinkingContent, ...]] | None:
        if attempt.binding is None:
            throttle = _PartialThrottle(runtime, frame, self.partial_interval_ms)
            try:
                streamed = await execute_provider(
                    provider, outgoing, context, throttle.observe, frame.settings
                )
            finally:
                await throttle.stop()
            # As in Pi, a failed progress commit does not fail the attempt: the
            # outcome settles through the usual invocation and Session checks.
            return streamed
        remote = self._remote(attempt)
        try:
            response = (
                await remote.start(provider, outgoing, context)
                if attempt.handle is None
                else await remote.poll(provider, outgoing, attempt.handle, context)
            )
        except asyncio.CancelledError:
            if context.signal.cancelled:
                return None
            await self._cancel(frame, attempt, runtime, context)
            _fail()
        except Exception:
            if not context.signal.cancelled:
                await self._cancel(frame, attempt, runtime, context)
            raise
        if isinstance(response, DeferredResponse):
            await _adopt_handle(remote, provider, response, frame, attempt, runtime)
            return None
        return ProviderTurnOutcome(result=response), ()

    async def request(
        self, record: Tree, runtime: TaskRuntime, context: TaskContext
    ) -> None:
        phase: Phase = record["state"]["checkpoint"]["phase"]
        frame = _read(record, phase, "request")
        attempt = GenerationAttempt.read(frame.to_tree())
        if (ending := runtime.restart_ending(record)) is not None:
            await self._limit(
                record, frame, attempt, runtime, context, salvage=ending == "salvage"
            )
            return
        if "restarts" in record:
            await self._charge(frame, phase, attempt, runtime, context)
            return
        if await _sleep_if_early(frame, attempt, runtime):
            return
        # DE22: the request phase resolves its hooks before any dispatch, so
        # a hook selected since prepare is never skipped on recovery.
        hooks = await self._request_hooks(frame, attempt, runtime, context)
        snapshot = cast(AgentProviderRequestSnapshot, frame.payload)

        async def start(tx: TaskTx, current: Tree) -> None:
            _current(current, frame)
            await _convert_partial(tx, frame)

        await runtime.commit(start)
        provider = await self._provider(frame)
        await runtime.commit(lambda tx, current: _current(current, frame))
        if context.signal.cancelled:
            return
        outgoing = replace(
            snapshot.request,
            identity=merge_client_identity(
                HARNESS_IDENTITY,
                self.identity,
                snapshot.request.identity,
            ),
        )
        blocked = await self._images_blocked(frame, attempt, runtime, context)
        # The frozen request keeps its images, as Pi stores them; the hooks
        # and the provider get them replaced as in the ordinary loop. After
        # the hooks again, for an image a hook added (a second pass changes
        # nothing else).
        outgoing = self._for_model(self._blocked(outgoing, blocked))

        # A poll sends no new request, so it runs no transform.
        if attempt.handle is None:
            outgoing = await before_provider_request(
                hooks, self.spec, outgoing, snapshot.request
            )
        outgoing = self._for_model(outgoing)
        if context.signal.cancelled or await _sleep_if_early(frame, attempt, runtime):
            return
        response = await self._dispatch(
            provider, outgoing, frame, attempt, runtime, context
        )
        if response is None:
            return
        outcome, buffered = response
        if context.signal.cancelled:
            return
        await self._receive(frame, phase, attempt, runtime, context, outcome, buffered)

    async def _request_hooks(
        self,
        frame: CanonicalCheckpoint,
        attempt: GenerationAttempt,
        runtime: TaskRuntime,
        context: TaskContext,
    ) -> HookRunner:
        try:
            source = self._source(runtime)
            return await phase_hooks(source, runtime, context, GENERATION_NAME)
        except UnadaptedHook:
            # A refused poll still owns its remote job: cancel it first.
            await self._cancel(frame, attempt, runtime, context)
            raise

    async def _receive(
        self,
        frame: CanonicalCheckpoint,
        phase: Phase,
        attempt: GenerationAttempt,
        runtime: TaskRuntime,
        context: TaskContext,
        outcome: ProviderTurnOutcome,
        buffered: tuple[TextContent | ThinkingContent, ...],
    ) -> None:
        saved = frame.settings
        assert saved is not None
        snapshot = cast(AgentProviderRequestSnapshot, frame.payload)
        _outcome_api(outcome, saved)
        # Own the exact provider result AND the completed fallback assistant
        # before either crosses the Session queue/suspension boundary.
        assistant = _assistant(
            outcome, snapshot, saved.pricing, buffered, saved.thinking
        )
        if outcome.result is not None and outcome.result.status is HarnessStatus.FAILED:
            from .generation_overflow import compact_overflow

            # DE29f2: an overflow waits for a compaction instead of failing.
            if await compact_overflow(self, frame, runtime, outcome, assistant):
                return
        if outcome.result is not None and is_managed_retry_eligible(outcome.result):
            if await self._charge(
                frame, phase, attempt, runtime, context, (outcome, assistant)
            ):
                return
        receipt = OwnedJson(
            {
                "identity": frame.identity,
                "request": encode_canonical(snapshot),
                "assistant": encode_canonical(assistant),
            }
        )
        settled = _frame("settle", "provider_outcome", frame.identity, outcome, saved)

        async def received(tx: TaskTx, current: Tree) -> Tree:
            _current(current, frame)
            (await tx.doc(PARTIAL_DOC))["blocks"] = []
            document = await tx.doc(RECEIPT_DOC)
            document.update(receipt.thaw())
            return {"status": "running", "checkpoint": settled.to_tree()}

        await runtime.commit(received)

    async def abort(
        self, record: Tree, runtime: TaskRuntime, context: TaskContext
    ) -> None:
        phase = record["state"]["checkpoint"].get("phase")
        frame = None
        if phase in ("request", "retry", "poll"):
            frame = _read(record, phase, "request")
            await self._cancel(
                frame, GenerationAttempt.read(frame.to_tree()), runtime, context
            )

        async def finish(tx: TaskTx, current: Tree) -> Tree:
            if frame is not None:
                _current(current, frame)
            # Pi's abort handler ends the run ``aborted``; the queue stays. A
            # run in finish or drain answered: it ends without a failure.
            ending = (
                None
                if phase in RUN_END_PHASES
                else await self._failure(tx, current, policy=False)
            )
            if phase in RUN_END_PHASES:
                # DE25c: a held product run ends; its inputs stay done.
                from .product_hold import end_held

                await end_held(self, tx, current, boundary=False)
            if frame is not None:
                await _convert_partial(tx, frame)
            if phase in ("tools", "blocked"):
                await _close_aborted_round(tx, current)
            if ending is not None:
                from .submissions import end_failed_run

                await end_failed_run(tx._tx, ending, "aborted")
            return {"status": "terminal", "outcome": {"status": "aborted"}}

        await runtime.commit(finish, context)

    async def settle(
        self, record: Tree, runtime: TaskRuntime, context: TaskContext
    ) -> None:
        frame = _read(record, "settle", "provider_outcome")
        outcome = cast(ProviderTurnOutcome, frame.payload)
        # DE25c2: the first onYield continue, asked before the commit; and
        # (DE22d2) whether an answer's agent selects afterRun (to finish).
        continuation, after_run = await answer_hooks(
            self, runtime, context, outcome, frame.settings
        )
        if context.signal.cancelled:
            return
        mode = await _round_mode(self, runtime, outcome)

        async def settlement(tx: TaskTx, current: Tree) -> Tree:
            _current(current, frame)
            receipt, snapshot, assistant = await _settled_receipt(tx, frame, outcome)
            ledger = await tx.doc(USAGE_DOC)
            draft = message_entry(assistant)
            draft["data"] = {"receipt": frame.to_tree(), "request": receipt["request"]}
            succeeded = (
                outcome.result is not None
                and outcome.result.status is HarnessStatus.SUCCEEDED
            )
            ordinary_answer = succeeded and not assistant.tool_calls
            # Pi takesContinuation, decided from the inbox before any write.
            yielded = await take_continuation(
                self, tx, current, continuation if ordinary_answer else None
            )
            if yielded is not None:
                entry = await tx.append_entry(draft)
                _record_usage(ledger, frame.identity["request"], entry.id, assistant)
                return await continue_run(self, tx, current, yielded, snapshot)
            identified = ordinary_answer and await self._run_of(tx, current)
            # A linked retry's run, read before the first table write (DE19c).
            retried = (
                await _retry_attempt(tx, current)
                if ordinary_answer and self.catalog is not None
                else None
            )
            # A failed response ends the run (Pi failModelError).
            ending = None if succeeded else await self._failure(tx, current)
            held = await hold_run(tx, current, self, ordinary_answer and after_run)
            entry = (
                await tx._append_run_answer(
                    draft, self.queue_modes, boundary=self._consumes_inbox()
                )
                if identified and held is None
                else await tx.append_entry(draft)
            )
            if retried is not None:
                from .submissions import record_attempt

                # A held run stays active for its run-end tasks (DE25c2).
                await record_attempt(
                    tx._tx,
                    current["conversationId"],
                    retried,
                    answer=entry.id,
                    end=held is None,
                )
            _record_usage(ledger, frame.identity["request"], entry.id, assistant)
            if held is not None:
                held.apply(tx, entry.id, entry.id)
                return held.finish(entry.id)
            if succeeded and assistant.tool_calls:
                sequential = mode.sequential_round(assistant, snapshot)
                return await admit_round(
                    tx, entry.id, assistant, snapshot, frame, sequential
                )
            terminal: Tree = {"status": "completed", "result": {"entryId": entry.id}}
            if not succeeded:
                terminal["status"] = "failed"
                terminal["error"] = {"message": INCOMPLETE_RESPONSE}
                await _end_model_error(tx, ending, assistant)
            return {"status": "terminal", "outcome": terminal}

        await runtime.commit(settlement)

    async def tools(
        self, record: Tree, runtime: TaskRuntime, context: TaskContext
    ) -> None:
        from .tool_history import ORDER_DOC, PREPARE_DOC

        frame = _read(record, "tools", "provider_outcome")
        if runtime.cut_off_too_often(record):
            await _end_cut_off(self, record, runtime, frame)
            return
        # DE25b: the phase's agent, read before the settling commit (Pi).
        agent = await round_agent(self._source(runtime), runtime)
        initial = _seed(record["input"])

        async def closed(tx: TaskTx, current: Tree) -> Tree:
            _current(current, frame)
            round_value, assistant, snapshot, results = await tx.tool_round()
            # DE25: a sequential round starts its next call first.
            started = await start_next(tx, frame)
            if started is not None:
                return started
            # DE25b: terminate and the turn limit end the run (reads only).
            ending = await prepare_settlement(
                self, tx, current, agent, round_value, snapshot, initial, results
            )
            boundary = None
            if (
                ending is None
                and self._consumes_inbox()
                and await self._run_of(tx, current)
            ):
                from .inbox import prepare_boundary, queue_modes
                from .submissions import active_run

                # Table reads precede the commit's first table write.
                run = await active_run(tx._tx, current["conversationId"], current["id"])
                boundary = await prepare_boundary(
                    tx._tx, current["conversationId"], queue_modes(self.queue_modes)
                )
            index = await tx.doc(ORDER_DOC)
            key = str(round_value["assistant"])
            ids = [id for id, _ in results]
            existing = index["rounds"].get(key)
            if existing is not None and list(existing) != ids:
                _fail()
            index["rounds"][key] = ids
            # DE25b2: add_tools and the last handoff's reset, before the end.
            reset = await apply_controls(
                self,
                tx,
                round_controls(results),
                (boundary, *settlement_boundaries(ending)),
            )
            if ending is not None:
                return await settle_round(tx, current, ending, reset)
            if boundary is not None:
                own = ids if reset is None else [*ids, reset]
                ended = await _post_tools(tx, current, run, boundary, round_value, own)
                if ended is not None:
                    return ended
            if self.catalog is not None:
                actual_header = (await tx.doc(HEADER)).snapshot().thaw()
                snapshot = self.catalog.next_snapshot(
                    actual_header, current["conversationId"], snapshot
                )
            seed = snapshot_provider_request(
                replace(
                    snapshot.request,
                    provider_turn_index=snapshot.request.provider_turn_index + 1,
                    attachments=(),
                )
            )
            next_value = await tx.doc(PREPARE_DOC)
            next_value["seed"] = encode_canonical(seed)
            prepared = _initial(encode_canonical(seed))
            return {"status": "running", "checkpoint": prepared}

        await runtime.commit(closed)

    async def finish(
        self, record: Tree, runtime: TaskRuntime, context: TaskContext
    ) -> None:
        await run_end.finish(self, record, runtime, context)

    async def drain(
        self, record: Tree, runtime: TaskRuntime, context: TaskContext
    ) -> None:
        await run_end.drain(self, record, runtime, context)


INCOMPLETE_RESPONSE = "Durable provider response did not complete"


async def _end_model_error(
    tx: TaskTx, ending: Any, assistant: AgentAssistantMessage
) -> None:
    """End the run of a failed response (Pi failModelError)."""
    if ending is None:
        return
    from .submissions import end_failed_run

    text = assistant.error_message or INCOMPLETE_RESPONSE
    await end_failed_run(tx._tx, ending, "model_error", detail=text)


async def _round_mode(
    driver: _Generation, runtime: TaskRuntime, outcome: ProviderTurnOutcome
) -> Any:
    """What makes a tool-calling answer's round sequential (DE25)."""
    result = outcome.result
    if result is None or result.status is not HarnessStatus.SUCCEEDED:
        return RoundMode()
    if not result.tool_calls:
        return RoundMode()
    return await round_mode(driver._source(runtime), runtime)


async def _settled_receipt(
    tx: TaskTx, frame: CanonicalCheckpoint, outcome: ProviderTurnOutcome
) -> tuple[Tree, AgentProviderRequestSnapshot, AgentAssistantMessage]:
    """The settle phase's stored receipt, its request and its answer, checked
    against the frame and the outcome."""
    receipt = (await tx.doc(RECEIPT_DOC)).snapshot().thaw()
    if type(receipt) is not dict or set(receipt) != {
        "identity",
        "request",
        "assistant",
    }:
        _fail()
    if OwnedJson(receipt["identity"]) != OwnedJson(frame.identity):
        _fail()
    snapshot = _seed(receipt["request"])
    assistant = decode_canonical(receipt["assistant"])
    if type(assistant) is not AgentAssistantMessage:
        _fail()
    assert isinstance(assistant, AgentAssistantMessage)
    if (assistant.provider, assistant.model) != (
        snapshot.request.provider_name,
        snapshot.request.model_id,
    ):
        _fail()
    version = receipt["assistant"]["codec_version"]
    assistant = _validate_receipt(frame, outcome, snapshot, assistant, version)
    return receipt, snapshot, assistant


async def _retry_attempt(tx: TaskTx, current: Tree) -> Any:
    """The run a linked retry generation answers for (DE19c), if any."""
    from .submissions import prepare_attempt

    return await prepare_attempt(tx._tx, current["conversationId"], current["id"])


async def _post_tools(
    tx: TaskTx,
    current: Tree,
    run: Any,
    boundary: Any,
    round_value: Tree,
    results: list[int],
) -> Tree | None:
    """Pi finishToolRound's postTools boundary for the generation's run.

    ``results`` are the run's entries of the round: its results and a
    handoff's reset (DE25b2), so a queued reset's ending keeps them.

    Selected steers join this run; native tool rounds continue in the same
    generation, so the run keeps its ID. A queued reset ends the run instead.
    """
    from .inbox import apply_boundary
    from .submissions import end_run, start_successor

    cid = current["conversationId"]
    placed = await apply_boundary(tx._tx, boundary, "postTools")
    if placed.reset:
        # The queued reset cut the run's context before an answer.
        await end_run(
            tx._tx,
            cid,
            run,
            reason="reset",
            end=max([round_value["assistant"], *results]),
        )
        if placed.users:
            await start_successor(
                tx._tx, cid, placed.users, placed.first, keep_failure=True
            )
        result = {"entryId": round_value["assistant"]}
        return {
            "status": "terminal",
            "outcome": {"status": "completed", "result": result},
        }
    for user in placed.users:
        tx._tx.place_submission(user.id, user.entry, run_id=current["id"])
        run["inputs"].append(user.id)
    return None


async def _end_cut_off(
    driver: _Generation,
    record: Tree,
    runtime: TaskRuntime,
    frame: CanonicalCheckpoint,
    *,
    salvage: bool = False,
) -> None:
    """End a generation cut off the restart limit times in a row (Pi 1.5 endCutOff).

    The task fails with the reason and its run ends ``restart_limit`` in the
    same commit, under afterFailedRun. ``settle`` only commits a provider
    outcome its receipt already holds and never ends here.
    """
    phase = record["state"]["checkpoint"]["phase"]
    text = (
        "The generation was interrupted "
        + cut_off_count(record["restarts"])
        + " in its "
        + phase
        + " phase"
    )

    async def ended(tx: TaskTx, current: Tree) -> Tree:
        from .scheduler_reports import interrupted

        _current(current, frame)
        interrupted(tx, runtime, text, "restart_limit", record.get("restarts"))
        ending = await driver._failure(tx, current)
        if salvage:
            await _convert_partial(tx, frame)
        if ending is not None:
            from .submissions import end_failed_run

            await end_failed_run(tx._tx, ending, "restart_limit", detail=text)
        return {
            "status": "terminal",
            "outcome": {
                "status": "failed",
                "error": {"message": text, "detail": {"reason": "restart_limit"}},
            },
        }

    await runtime.commit(ended)


async def _background_compaction(
    runtime: TaskRuntime, spec: NativeModelSpec, cutoff: int, frame: CanonicalCheckpoint
) -> Task[Any, Any, Any] | None:
    """The compaction to start in the preparation commit (DE29e), only with
    a ``pi.compaction`` definition registered on this scheduler; without
    one no compaction module is loaded. None after a blocking one (DE29f1)."""
    from .task_values import identity

    if "compacted" in frame.to_tree():
        return None

    scheduler = runtime._scheduler
    with scheduler._guard:
        bindings = scheduler._definition_generation.bindings
    if identity("pi.compaction") not in bindings:
        return None
    from .generation_compaction import background_threshold

    return await background_threshold(runtime, spec, cutoff)


def _blocking(runtime: TaskRuntime, spec: NativeModelSpec) -> Any:
    """The blocking threshold's inputs (DE29f1), read when ``prepare``
    starts; ``None`` without a registered ``pi.compaction`` definition."""
    from .task_values import identity

    scheduler = runtime._scheduler
    with scheduler._guard:
        bindings = scheduler._definition_generation.bindings
    if identity("pi.compaction") not in bindings:
        return None
    from .generation_compaction import blocking_inputs

    return blocking_inputs(runtime, spec)


async def _wait_blocking(
    tx: TaskTx,
    frame: CanonicalCheckpoint,
    view: ContextView,
    planned: Any,
    spec: NativeModelSpec,
    inputs: Any,
) -> Tree | None:
    """Above the blocking threshold, the state that waits for a new blocking
    compaction (DE29f1); else ``None``."""
    if inputs is None:
        return None
    from .generation_compaction import blocks, wait_blocking

    definition, policy = inputs
    if not blocks(view, planned, spec, policy):
        return None
    return await wait_blocking(tx, definition, frame.to_tree())


async def _start_background(tx: TaskTx, definition: Task[Any, Any, Any] | None) -> None:
    if definition is not None:
        from .generation_compaction import start_background

        await start_background(tx, definition)


def _safe(
    handler: Callable[[Tree, TaskRuntime, TaskContext], Awaitable[None]],
) -> Callable[[Tree, TaskRuntime, TaskContext], Awaitable[None]]:
    async def invoke(record: Tree, runtime: TaskRuntime, context: TaskContext) -> None:
        try:
            await handler(record, runtime, context)
        except UnadaptedHook:
            # Names only host extensions and hooks: safe to persist.
            raise
        except Exception:  # noqa: BLE001 - transport/private construction diagnostics cannot enter task faults
            _fail()

    return invoke


async def _close_aborted_round(tx: TaskTx, parent: Tree) -> None:
    """Close each stored model call before the generation retires its round doc."""
    from .scheduler import _tasks
    from .tool_graph import owned_child, result, result_value, round_context, started
    from .tool_history import ORDER_DOC

    value, assistant, _ = await round_context(tx._tx, parent, aborting=True)
    rows = await _tasks(tx._tx)
    outputs: list[int | AgentToolResultMessage] = []
    for call, slot in zip(assistant.tool_calls, value["slots"], strict=True):
        if not started(slot):
            # Never started: the abort keeps it from running (DE25).
            outputs.append(unstarted_result(call, slot))
            continue
        if "taskId" in slot:
            child = owned_child(parent, value["assistant"], call, slot, rows)
            state = child["state"]
            if state["status"] != "terminal":
                _fail()
            ending = state["outcome"]
            if ending["status"] == "aborted" and "result" in ending:
                found = await tx.entry(ending["result"]["entryId"])
                if found is None:
                    _fail()
                result_value(found, parent, value["assistant"], call, slot)
                outputs.append(found.id)
                continue
            if "result" not in ending and slot.get("unoffered") is True:
                outputs.append(unstarted_result(call, slot))
                continue
            if "result" not in ending:
                outputs.append(ended_result(call, ending))
                continue
        entry_id, _message = await result(
            tx._tx, parent, value["assistant"], call, slot, rows
        )
        outputs.append(entry_id)
    ordered = []
    for output in outputs:
        ordered.append(
            output
            if isinstance(output, int)
            else (await tx.append_entry(message_entry(output))).id
        )
    index = await tx.doc(ORDER_DOC)
    index["rounds"][str(value["assistant"])] = ordered


def _capture_generation(
    spec: NativeModelSpec,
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
    retry: GenerationRetry = DEFAULT_RETRY,
    deferred: DeferredProvider | None = None,
    partial_interval_ms: float = DEFAULT_PARTIAL_INTERVAL_MS,
    agent: bool = False,
    block_images: bool | Callable[[], bool] = False,
) -> _Generation:
    """Fixed native construction; input is an encoded request snapshot seed.

    Preparation replaces only its history with supported committed model entries
    and establishes provider session identity. Explicit hooks and sequential-round
    controls have no admitted input surface here (extension providers: DE44zd)."""
    spec, config, environment = own_construction_inputs(spec, config, env)
    validate_client_identity(identity)
    binding = None if deferred is None else deferred.binding
    if (
        type(retry) is not GenerationRetry
        or deferred is not None
        and (type(binding) is not str or not binding)
        or type(partial_interval_ms) not in (int, float)
        or not math.isfinite(partial_interval_ms)
        or partial_interval_ms < 0
        or type(agent) is not bool
        or type(block_images) is not bool
        and not callable(block_images)
        or type(spec.input) is not tuple
    ):
        _fail()
    driver = _Generation(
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
        retry,
        deferred,
        binding,
        partial_interval_ms=float(partial_interval_ms),
        agent=agent,
        block_images=block_images,
    )
    return driver


def _generation_definition(driver: _Generation) -> Task[Any, Any, Any]:
    phases = {
        "prepare": _safe(driver.prepare),
        "request": _safe(driver.request),
        "poll": _safe(driver.request),
        "retry": _safe(driver.retry),
        "settle": _safe(driver.settle),
        "tools": _safe(driver.tools),
        "finish": _safe(driver.finish),
        "drain": _safe(driver.drain),
    }
    abort = _safe(driver.abort)
    task = define_task(
        GENERATION_NAME,
        GENERATION_VERSION,
        _initial,
        phases,
        abort,
        migrate=migrate_generation,
        support=ExecutionSupport(
            {
                "family": "generation",
                "version": 1,
                **(
                    {"deferred_binding": driver.deferred_binding}
                    if driver.deferred_binding is not None
                    else {}
                ),
                # Inspection and tool tasks see that it reads an agent.
                **({"agent": True} if driver.agent else {}),
                "provider": driver.spec.provider_name,
                "model": driver.spec.model_id,
                "api": driver.spec.api,
                "thinking": driver.thinking,
                "options": encode_options(driver.options),
                "pricing": encode_pricing(driver.pricing),
            }
        ),
    )
    return task


def define_generation(
    spec: NativeModelSpec,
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
    retry: GenerationRetry = DEFAULT_RETRY,
    deferred: DeferredProvider | None = None,
    partial_interval_ms: float = DEFAULT_PARTIAL_INTERVAL_MS,
    agent: bool = False,
    block_images: bool | Callable[[], bool] = False,
) -> Task[Any, Any, Any]:
    """Capture ordinary native construction without a product catalog binding.

    Streamed partials commit deferred at most every ``partial_interval_ms``.
    With ``agent=True``, each prepare reads the conversation's ``pi.agent``
    (DE21c, ``generation_agent.py``) through the agent source of the
    scheduler that runs it (DE23b). ``block_images`` is the host's
    ``images.blockImages``, a value or a getter such as
    ``SettingsManager.get_block_images`` read once per dispatch: when set,
    the request sends placeholders for images, as the ordinary loop does.
    """
    return _generation_definition(
        _capture_generation(
            spec,
            auth_path=auth_path,
            env=env,
            runtime_api_key=runtime_api_key,
            config=config,
            thinking=thinking,
            options=options,
            pricing=pricing,
            http_client=http_client,
            identity=identity,
            retry=retry,
            deferred=deferred,
            partial_interval_ms=partial_interval_ms,
            agent=agent,
            block_images=block_images,
        )
    )
