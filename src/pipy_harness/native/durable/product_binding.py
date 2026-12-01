"""One private product header; guarded reads reuse the Session authority."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, cast

from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.agent.request import AgentProviderRequestSnapshot

from .canonical_codec import decode_canonical, encode_canonical
from .codec import OwnedJson
from .documents import resolve
from .execution_support import ExecutionSupport
from .generation import message_entry
from .generation_tasks import GENERATION_NAME, GENERATION_VERSION
from .inspection_read import conversations, entries, peek_document, tasks
from .product_values import DurableProductError, DurableRunSelection
from .provider_checkpoint import FAMILIES
from .records import SubmissionId, safe_integer
from .recovery_catalog import HEADER
from .resolution import AUDIT, _winner_binding
from .session_core import SyncTx
from .storage import DocumentQuery, Storage, SubmissionQuery
from .submissions import LIVE, RUN, end_unanswered, start_run
from .tool_values import _model_declaration

Tree = dict[str, Any]


def header(storage: Storage, path: Path, workspace: Path) -> Tree:
    from .records import DocumentId

    _, address = resolve(HEADER)
    record = storage.find_document(address)
    if record is None:
        raise DurableProductError("uninitialized_product")
    stored = storage.document(DocumentId(record.id))
    if stored is None:
        raise DurableProductError("incompatible")
    found = stored.to_tree()
    if found["version"] != 1 or found["record"] != record.to_tree():
        raise DurableProductError("incompatible")
    value = found["value"]
    if (
        type(value) is not dict
        or (set(value) - {"initial_request_id", "latest_generation"})
        != {
            "version",
            "path",
            "workspace",
            "conversation",
            "selection",
            "tools",
            "template",
            "initial_entry",
            "initial_generation",
        }
        or type(value["version"]) is not int
        or value["version"] != 1
    ):
        raise DurableProductError("incompatible")
    if value["path"] != str(path) or value["workspace"] != str(workspace):
        raise DurableProductError("incompatible")
    safe_integer(value["conversation"])
    selected = value["selection"]
    if (
        type(selected) is not list
        or len(selected) != 3
        or any(type(s) is not str for s in selected)
    ):
        raise DurableProductError("incompatible")
    template = decode_canonical(value["template"])
    if type(template) is not AgentProviderRequestSnapshot:
        raise DurableProductError("incompatible")
    request = template.request
    if (
        request.cwd != workspace
        or request.session_id is not None
        or request.provider_name != selected[0]
        or request.model_id != selected[1]
        or request.user_prompt
        or request.messages
        or request.provider_header_callback is not None
    ):
        raise DurableProductError("incompatible")
    _profile(value, template, workspace)
    _structure(storage, value)
    return cast(Tree, value)


def _profile(
    value: Tree, template: AgentProviderRequestSnapshot, workspace: Path
) -> None:
    from pipy_harness.native.tools.base import ToolDefinition

    if value["selection"][2] not in FAMILIES:
        raise DurableProductError("incompatible")
    tool = ExecutionSupport(value["tools"]).to_tree()
    if tool["family"] != "model_tool" or tool["workspace"] != str(workspace):
        raise DurableProductError("incompatible")
    advertised = []
    for name, row in tool["tools"].items():
        definition = decode_canonical(row["advertised"])
        if type(definition) is not ToolDefinition or definition.name != name:
            raise DurableProductError("incompatible")
        advertised.append(definition)
    if tuple(_model_declaration(tool) for tool in advertised) != tuple(
        _model_declaration(tool) for tool in template.request.available_tools
    ):
        raise DurableProductError("incompatible")


def _structure(storage: Storage, value: Tree) -> None:
    rows = conversations(storage)
    if not any(r == {"id": value["conversation"]} for r in rows):
        raise DurableProductError("incompatible")
    # A generic empty kernel root may coexist. No other product/history owner
    # is inferred from row order or numerical identities.
    for row in rows:
        if row["id"] != value["conversation"] and (
            entries(storage, row["id"]) or tasks(storage, row["id"])
        ):
            raise DurableProductError("foreign_live_task")
    initial = value["initial_generation"]
    if "initial_request_id" in value and (
        initial is None or type(value["initial_request_id"]) is not str
    ):
        raise DurableProductError("incompatible")
    if (initial is None) != (value["initial_entry"] is None):
        raise DurableProductError("incompatible")
    if initial is None:
        # Only continue runs precede the first input; they place no entry.
        if "latest_generation" not in value and (
            entries(storage, value["conversation"])
            or tasks(storage, value["conversation"])
        ):
            raise DurableProductError("incompatible")
    else:
        bound_seed(storage, value)

    if "latest_generation" in value:
        if "initial_request_id" in value:
            raise DurableProductError("incompatible")
        _latest_run(storage, value, initial)


def _latest_run(storage: Storage, value: Tree, initial: int | None) -> None:
    latest = safe_integer(value["latest_generation"])
    run = run_membership(storage, value["conversation"], latest)
    # A boundary's run may start at a write; its seed is its first input.
    first_input = storage.submission(SubmissionId(run["inputs"][0]))
    fields = {} if first_input is None else first_input.to_tree()
    if (fields.get("runId"), fields.get("conversationId")) != (
        latest,
        value["conversation"],
    ):
        raise DurableProductError("incompatible")
    if fields.get("type") == "continue":
        _continue_run(storage, value, run, latest)
        return
    if "entry" not in fields:
        raise DurableProductError("incompatible")
    _opener(storage, value["conversation"], run, safe_integer(fields["entry"]))
    # A kept item that a continue placed can lead a run before any input
    # admission set the initial binding; it was placed like a boundary's.
    bound_seed(
        storage,
        {**value, "initial_generation": latest, "initial_entry": fields["entry"]},
        boundary=latest != initial,
    )


def _continue_run(storage: Storage, value: Tree, run: Tree, latest: int) -> None:
    """A run a continue started without kept items: the template seed.

    Steers a postTools boundary placed may follow the continue; they are
    inputs with entries. The run opens at the failed run's first entry, if
    any.
    """
    from .records import TaskId

    for sid in run["inputs"][1:]:
        found = storage.submission(SubmissionId(safe_integer(sid)))
        fields = {} if found is None else found.to_tree()
        if fields.get("type") != "input" or "entry" not in fields:
            raise DurableProductError("incompatible")
    if "first" in run:
        _opener(storage, value["conversation"], run, safe_integer(run["first"]))
    root = storage.task(TaskId(latest))
    if root is None:
        raise DurableProductError("incompatible")
    validate_generation(cast(Tree, root.to_tree()), value, value["template"])


def _opener(storage: Storage, cid: int, run: Tree, seed_entry: int) -> None:
    """A run opens at its seed input or at a write placed before it."""
    from .records import ConversationId, EntryId

    first = run.get("first")
    if (
        type(first) is not int
        or first > seed_entry
        or storage.entry(EntryId(first), conversation_id=ConversationId(cid)) is None
    ):
        raise DurableProductError("incompatible")


def run_membership(storage: Storage, cid: int, generation: int) -> Tree:
    saved = peek_document(storage, RUN, cid, key=str(generation))
    if saved is None:
        raise DurableProductError("incompatible")
    run = saved["value"]
    if (
        type(run) is not dict
        or run.get("runId") != generation
        or run.get("taskId") != generation
        or type(run.get("active")) is not bool
        or type(run.get("inputs")) is not list
        or not run["inputs"]
    ):
        raise DurableProductError("incompatible")
    return run


def settle_stranded_run(tx: SyncTx, storage: Storage, value: Tree) -> None:
    """End a latest run whose generation failed before DE19d settled runs.

    Such a store keeps the run active and its inputs placed after a terminal
    failed, faulted, aborted or orphaned generation. Opening it ends the run
    from the committed outcome, as the failure commit now does (without
    afterFailedRun: the queue stays). Only a quiescent store without retry
    edges qualifies.
    """
    latest = value.get("latest_generation")
    if latest is None:
        return
    cid = value["conversation"]
    run = run_membership(storage, cid, latest)
    rows = tasks(storage)
    if not run["active"] or any(r["state"]["status"] != "terminal" for r in rows):
        return
    row = next((r for r in rows if r["id"] == latest), None)
    if row is None or row["kind"] != GENERATION_NAME or retry_edges(storage, value):
        return
    ids = run["inputs"]
    if len(ids) != len(set(ids)) or not all(
        _placed_member(storage, cid, latest, sid) for sid in ids
    ):
        return
    _settle_stranded(tx, storage, cid, latest, row["state"]["outcome"])


def _placed_member(storage: Storage, cid: int, run: int, sid: object) -> bool:
    if type(sid) is not int:
        return False
    record = storage.submission(SubmissionId(sid))
    fields = {} if record is None else record.to_tree()
    return (
        fields.get("conversationId"),
        fields.get("runId"),
        fields.get("type"),
        fields.get("status"),
    ) == (cid, run, "input", "placed")


def _settle_stranded(
    tx: SyncTx, storage: Storage, cid: int, generation: int, outcome: Tree
) -> None:
    ending = _stranded_ending(storage, cid, outcome)
    if ending is None:
        return
    reason, detail, settlement = ending
    draft = tx.doc(RUN, conversation_id=cid, key=str(generation), seed=None)
    live = tx.doc(LIVE, conversation_id=cid)
    end_unanswered(tx, draft, live, reason, detail, settlement)


def _stranded_ending(
    storage: Storage, cid: int, outcome: Tree
) -> tuple[str, str | None, Tree | None] | None:
    from pipy_harness.native.agent.messages import AgentAssistantMessage

    from .records import ConversationId, EntryId

    status = outcome["status"]
    error = outcome.get("error", {})
    if status == "aborted":
        return "aborted", None, None
    if status == "faulted":
        return "faulted", error.get("message"), None
    if status == "orphaned":
        reason = outcome["reason"]
        return "orphaned", reason, {"status": "unanswered", "reason": reason}
    if status != "failed":
        return None
    cause = error.get("detail", {}).get("reason")
    if cause in ("interrupted", "restart_limit"):
        return cause, error.get("message"), None
    text = error.get("message")
    target = outcome.get("result", {}).get("entryId")
    found = None
    if type(target) is int:
        found = storage.entry(EntryId(target), conversation_id=ConversationId(cid))
    if found is not None:
        model = cast(Tree, found.entry.to_tree()).get("model", [])
        message = decode_canonical(model[0]) if len(model) == 1 else None
        if type(message) is AgentAssistantMessage and message.error_message:
            text = message.error_message
    return "model_error", text, None


def adopt_initial(tx: SyncTx, storage: Storage, value: Tree) -> None:
    """Only DE18a's validated single seed can confer a historical request key."""
    cid, task, entry = (
        value["conversation"],
        value["initial_generation"],
        value["initial_entry"],
    )
    rows = tasks(storage, cid)
    history = entries(storage, cid)
    if (
        {r["id"] for r in rows if r["kind"] == GENERATION_NAME}
        != {task, *retry_edges(storage, value)}
        or [i for i, e in history.items() if e.to_tree()["kind"] == "pi.user"]
        != [entry]
        or storage.scan_submissions(SubmissionQuery({"conversationId": cid}), 1).items
    ):
        raise DurableProductError("incompatible")
    state = next(r["state"] for r in rows if r["id"] == task)
    answer = None
    if state["status"] == "terminal" and state["outcome"]["status"] == "completed":
        outcome = state["outcome"]
        answer = outcome.get("result", {}).get("entryId")
        found = history.get(answer)
        if found is None or (
            found.to_tree().get("byTaskId"),
            found.to_tree()["kind"],
        ) != (task, "pi.assistant"):
            raise DurableProductError("incompatible")
    start_run(tx, cid, entry, task, value["initial_request_id"], answer=answer)
    if (
        state["status"] == "terminal"
        and answer is None
        and not retry_edges(storage, value)
    ):
        # A failed initial run ends in the adoption commit (DE19d).
        _settle_stranded(tx, storage, cid, task, state["outcome"])
    binding = tx.doc(HEADER)
    del binding["initial_request_id"]
    binding["latest_generation"] = task


def seed(
    template: AgentProviderRequestSnapshot, message: AgentUserMessage
) -> AgentProviderRequestSnapshot:
    return replace(
        template,
        request=replace(
            template.request,
            user_prompt=message.content.value,
            messages=(message,),
        ),
    )


def bound_seed(
    storage: Storage, value: Tree, *, boundary: bool = False
) -> AgentProviderRequestSnapshot:
    from .records import EntryId, TaskId

    safe_integer(value["initial_generation"])
    safe_integer(value["initial_entry"])
    lookup = storage.entry(
        EntryId(value["initial_entry"]), conversation_id=value["conversation"]
    )
    root = storage.task(TaskId(value["initial_generation"]))
    if lookup is None or root is None:
        raise DurableProductError("incompatible")
    entry = cast(Tree, lookup.entry.to_tree())
    kind = entry.get("kind")
    # Only a boundary places a queued input, possibly as an application
    # entry, in the commit of the generation that ends or continues a run.
    own = kind == "pi.user" or (
        boundary and type(kind) is str and not kind.startswith("pi.")
    )
    placed_by = entry.get("byTaskId")
    if placed_by is not None and boundary:
        owner = storage.task(TaskId(safe_integer(placed_by)))
        if owner is None or (
            owner.to_tree()["kind"],
            owner.to_tree()["conversationId"],
        ) != (GENERATION_NAME, value["conversation"]):
            raise DurableProductError("incompatible")
    elif placed_by is not None:
        raise DurableProductError("incompatible")
    if not own or type(entry.get("model")) is not list:
        raise DurableProductError("incompatible")
    message = decode_canonical(entry["model"][0])
    if type(message) is not AgentUserMessage:
        raise DurableProductError("incompatible")
    assert isinstance(message, AgentUserMessage)
    expected_entry = {
        **message_entry(message),
        "kind": kind,
        **({"data": entry["data"]} if "data" in entry and kind != "pi.user" else {}),
        **({} if placed_by is None else {"byTaskId": placed_by}),
        "id": value["initial_entry"],
        "conversationId": value["conversation"],
    }
    # Compare owned values in the stored key order; opaque application data
    # can be deeper than a recursive Python comparison allows.
    if set(entry) != set(expected_entry) or OwnedJson(entry) != OwnedJson(
        {k: expected_entry[k] for k in entry}
    ):
        raise DurableProductError("incompatible")
    template = decode_canonical(value["template"])
    if type(template) is not AgentProviderRequestSnapshot:
        raise DurableProductError("incompatible")
    expected = seed(template, message)
    validate_generation(cast(Tree, root.to_tree()), value, encode_canonical(expected))
    return expected


def validate_generation(row: Tree, value: Tree, expected: object) -> None:
    if (
        (row["kind"], row["version"]) != (GENERATION_NAME, GENERATION_VERSION)
        or row["conversationId"] != value["conversation"]
        or "owner" in row
        or OwnedJson(row["input"]) != OwnedJson(expected)
    ):
        raise DurableProductError("incompatible")


def owns_round(storage: Storage, value: Tree, generation: int) -> bool:
    """Whether a generation owns a product round: the initial run, its retry
    winners, or a run a boundary or admission started (its persisted run
    document, which outlives the run)."""
    if generation == value["initial_generation"] or generation in retry_edges(
        storage, value
    ):
        return True
    try:
        run = run_membership(storage, value["conversation"], generation)
    except DurableProductError:
        return False
    entries_of = _member_entries(storage, value["conversation"], run, generation)
    if entries_of is None:
        return False
    try:
        if _first_is_input(storage, run):
            _opener(storage, value["conversation"], run, entries_of[0])
        elif "first" in run:
            # A continue-led run opens at the failed run's first entry.
            _opener(storage, value["conversation"], run, safe_integer(run["first"]))
    except DurableProductError:
        return False
    return True


def _member_entries(
    storage: Storage, cid: int, run: Tree, generation: int
) -> list[int] | None:
    """The entries of a run's inputs, if each names this run.

    At most one continue, which places no entry.
    """
    entries_of: list[int] = []
    continues = 0
    for sid in run["inputs"]:
        found = storage.submission(SubmissionId(safe_integer(sid)))
        fields = {} if found is None else found.to_tree()
        if (fields.get("conversationId"), fields.get("runId")) != (cid, generation):
            return None
        if fields.get("type") == "continue":
            continues += 1
            if continues > 1:
                return None
        elif "entry" in fields:
            entries_of.append(safe_integer(fields["entry"]))
        else:
            return None
    return entries_of


def _first_is_input(storage: Storage, run: Tree) -> bool:
    found = storage.submission(SubmissionId(safe_integer(run["inputs"][0])))
    return found is not None and found.to_tree()["type"] == "input"


def retry_edges(storage: Storage, value: Tree) -> dict[int, tuple[int, Tree]]:
    """Validate every generation winner, including progressed descendant rows."""

    if value["initial_generation"] is None:
        # Before the first input only continue runs exist; DE11 retries none.
        return {}
    expected = encode_canonical(bound_seed(storage, value))
    cid = value["conversation"]
    result: dict[int, tuple[int, Tree]] = {}
    sources: set[int] = set()
    cursor = None
    while True:
        page = storage.scan_documents(
            DocumentQuery(
                {
                    "scope": {"kind": "conversation", "conversationId": cid},
                    "at": "current",
                    "kind": AUDIT.kind,
                }
            ),
            128,
            cursor,
        )
        for record in page.items:
            source, audit = _audit(storage, record.id, cid, value, expected)
            if audit["proposal"]["new_request"] is None:
                continue
            new_id = audit["new_task_id"]
            if source["id"] in sources or new_id in result:
                raise DurableProductError("incompatible")
            sources.add(source["id"])
            result[new_id] = (source["id"], audit)
        cursor = page.next
        if cursor is None:
            break
    root = value["initial_generation"]
    for child in result:
        seen: set[int] = set()
        while child != root:
            if child in seen or child not in result:
                raise DurableProductError("incompatible")
            seen.add(child)
            child = result[child][0]
    return result


def _audit(
    storage: Storage, record_id: int, cid: int, value: Tree, expected: object
) -> tuple[Tree, Tree]:
    from .records import DocumentId, TaskId, TaskRecord

    found = storage.document(DocumentId(record_id))
    if found is None or found.to_tree()["version"] != 1:
        raise DurableProductError("incompatible")
    audit = found.to_tree()["value"]
    if (
        type(audit) is not dict
        or set(audit) != {"version", "proposal", "source", "new_task_id"}
        or type(audit["version"]) is not int
        or audit["version"] != 1
    ):
        raise DurableProductError("incompatible")
    proposal = audit["proposal"]
    source = cast(Tree, TaskRecord(audit["source"]).to_tree())
    new = storage.task(TaskId(audit["new_task_id"]))
    old = storage.task(TaskId(source["id"]))
    if old is None or new is None:
        raise DurableProductError("incompatible")
    _winner_binding(
        source, cast(Tree, old.to_tree()), cast(Tree, new.to_tree()), cid, proposal
    )
    if proposal["new_request"] is not None:
        validate_generation(source, value, expected)
        validate_generation(cast(Tree, new.to_tree()), value, expected)
        if OwnedJson(proposal["new_request"]) != OwnedJson(expected):
            raise DurableProductError("incompatible")
    return source, cast(Tree, audit)


def select_run(
    storage: Storage, value: Tree, selection: DurableRunSelection | None
) -> Tree:
    from .inspection_read import peek_document
    from .records import TaskId

    if value["initial_generation"] is None and "latest_generation" not in value:
        raise DurableProductError("no_input")
    edges = retry_edges(storage, value)
    if selection is None:
        if edges:
            raise DurableProductError("selection_required")
        task_id = safe_integer(
            value.get("latest_generation", value["initial_generation"])
        )
    else:
        if type(selection) is not DurableRunSelection or selection.task_id not in edges:
            raise DurableProductError("incompatible")
        task_id = selection.task_id
        audit = peek_document(
            storage, AUDIT, value["conversation"], key=selection.resolution_nonce
        )
        if audit is None or OwnedJson(audit["value"]) != OwnedJson(edges[task_id][1]):
            raise DurableProductError("incompatible")
    row = storage.task(TaskId(task_id))
    if row is None:
        raise DurableProductError("incompatible")
    result = cast(Tree, row.to_tree())
    if result["state"]["status"] == "terminal":
        _terminal_leaf(storage, result)
    return result


def _terminal_leaf(storage: Storage, row: Tree) -> None:
    # A terminal fast path never bypasses the existing ownership invariant.
    # This is a refusal guard, not dispatch or general DE15 graph recovery.
    if any(
        child.get("owner") == row["id"] and child["state"]["status"] != "terminal"
        for child in tasks(storage)
    ):
        raise DurableProductError("incompatible")
    if any(
        conversation.get("owner", {}).get("taskId") == row["id"]
        for conversation in conversations(storage)
    ):
        raise DurableProductError("incompatible")
