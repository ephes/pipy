"""One private product header; guarded reads reuse the Session authority."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.agent.request import AgentProviderRequestSnapshot

from .canonical_codec import decode_canonical, encode_canonical
from .codec import OwnedJson
from .documents import resolve
from .execution_support import ExecutionSupport
from .extension_provider import API as EXTENSION_API
from .generation import message_entry
from .generation_tasks import (
    GENERATION_NAME,
    generation_row,
)
from .inspection_read import conversations, entries, peek_document, tasks
from .legacy_import import CHILD_KIND, SEED_KIND
from .product_values import DurableProductError, DurableRunSelection
from .provider_checkpoint import FAMILIES
from .records import SubmissionId, TaskId, safe_integer
from .recovery_catalog import HEADER
from .resolution import AUDIT, _winner_binding
from .session_core import SyncTx
from .storage import DocumentQuery, Storage, SubmissionQuery
from .submissions import LIVE, RETRY_RUN, RUN, end_unanswered, start_run
from .tool_values import _model_declaration

Tree = dict[str, Any]
# The native session-ID alphabet (``session_tree.validate_session_id``).
_SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


def _legacy_keys(value: Tree) -> None:
    # A store staged from a native tree (DE41) names the imported session.
    # Product openers without this key refuse such a store as incompatible.
    if "legacy_import" in value and type(value["legacy_import"]) is not str:
        raise DurableProductError("incompatible")
    # Its first admission seeded the imported history as context (DE41).
    # Openers that predate the key refuse the store as incompatible.
    if "legacy_seed" in value and (
        "legacy_import" not in value or type(value["legacy_seed"]) is not int
    ):
        raise DurableProductError("incompatible")
    # A born-durable ordinary session names its outer identity (DE44a); an
    # imported store already names the native one in ``legacy_import``.
    if "session_id" in value and (
        "legacy_import" in value
        or type(value["session_id"]) is not str
        or not _SESSION_ID.fullmatch(value["session_id"])
    ):
        raise DurableProductError("incompatible")


def stored_header(storage: Storage) -> object:
    """The committed header value, unchecked; ``header`` validates it."""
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
    return found["value"]


def header(storage: Storage, path: Path, workspace: Path) -> Tree:
    value = stored_header(storage)
    if (
        type(value) is not dict
        or (
            set(value)
            - {
                "initial_request_id",
                "latest_generation",
                "legacy_import",
                "legacy_seed",
                "session_id",
                "session_name",
                "parent_session",
                "history_agent",
                "verification",
                "bindings",
            }
        )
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
    if any(
        type(value[k]) is not str
        for k in ("parent_session", "session_name")
        if k in value
    ):
        raise DurableProductError("incompatible")
    if "parent_session" in value and "session_id" not in value:
        raise DurableProductError("incompatible")
    # A child whose parent continues with the history agent (DE44q with
    # DE44r): it continues with it as well, whatever its copied rows show.
    if "history_agent" in value and (
        value["history_agent"] is not True or "parent_session" not in value
    ):
        raise DurableProductError("incompatible")
    _legacy_keys(value)
    # The first DE13e verifier decision marks the store (storage format, not
    # catalog). Openers that predate the member refuse it as incompatible.
    if "verification" in value and (
        type(value["verification"]) is not int or value["verification"] != 1
    ):
        raise DurableProductError("incompatible")
    safe_integer(value["conversation"])
    _profile(value, _selection(value, workspace), workspace)
    _bindings(value, workspace)
    _structure(storage, value)
    return cast(Tree, value)


def _selection(binding: Tree, workspace: Path) -> AgentProviderRequestSnapshot:
    """A selection binding's request template, checked against its
    selection (provider, model, API family)."""
    selected = binding["selection"]
    if (
        type(selected) is not list
        or len(selected) != 3
        or any(type(s) is not str for s in selected)
    ):
        raise DurableProductError("incompatible")
    template = decode_canonical(binding["template"])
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
    return template


def _bindings(value: Tree, workspace: Path) -> None:
    """DE43c5: the selection bindings a model change replaced, oldest
    first. Each holds the generations up to ``through`` (its newest task
    when it was replaced); openers that predate the key refuse the store.
    A binding a catalog change replaced (DE44p) keeps its own ``tools``
    (openers that predate that key refuse it); others share the header's."""
    if "bindings" not in value:
        return
    found = value["bindings"]
    if type(found) is not list or not found:
        raise DurableProductError("incompatible")
    last = 0
    for binding in found:
        if type(binding) is not dict or set(binding) - {"tools"} != {
            "through",
            "selection",
            "template",
        }:
            raise DurableProductError("incompatible")
        through = safe_integer(binding["through"])
        if through < last:
            raise DurableProductError("incompatible")
        last = through
        _profile(
            {
                **value,
                "selection": binding["selection"],
                "tools": binding.get("tools", value["tools"]),
            },
            _selection(binding, workspace),
            workspace,
        )


def template_for(value: Tree, run_id: int) -> Any:
    """The encoded template the run ``run_id`` was seeded from: the binding
    in force when its first generation was created (DE43c5)."""
    for binding in value.get("bindings", ()):
        if run_id <= binding["through"]:
            return binding["template"]
    return value["template"]


def earlier_binding(value: Tree, run_id: int) -> bool:
    """Whether ``run_id`` was seeded before a model change."""
    return any(run_id <= b["through"] for b in value.get("bindings", ()))


def _profile(
    value: Tree, template: AgentProviderRequestSnapshot, workspace: Path
) -> None:
    from pipy_harness.native.tools.base import ToolDefinition

    if value["selection"][2] not in FAMILIES | {EXTENSION_API}:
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


def _ancestors(rows: list[Tree], cid: int) -> set[int]:
    """The conversations a product fork (DE30f) was made from: the bound
    conversation's ownerless fork chain. Only ownerless product
    conversations qualify, so a task-owned fork never binds."""
    by_id = {row["id"]: row for row in rows}
    found: set[int] = set()
    current = by_id.get(cid)
    while current is not None and set(current) <= {"id", "parent"}:
        if "parent" not in current:
            return found
        parent = current["parent"]["conversationId"]
        if parent in found or parent == cid:
            break
        found.add(parent)
        current = by_id.get(parent)
    raise DurableProductError("incompatible")


def _structure(storage: Storage, value: Tree) -> None:
    rows = conversations(storage)
    cid = value["conversation"]
    # The bound conversation, or the fork a product fork rebound it to; its
    # ancestors keep the history it inherits (DE30f).
    history = _ancestors(rows, cid)
    # A generic empty kernel root may coexist. No other product/history owner
    # is inferred from row order or numerical identities.
    for row in rows:
        if (
            row["id"] != cid
            and row["id"] not in history
            and (entries(storage, row["id"]) or tasks(storage, row["id"]))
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
        # A host's display-only entries may (Pi ``Tx.appendEntry`` has no
        # admission check); they carry nothing a run reads.
        if "latest_generation" not in value and (
            not all(
                display_only(record)
                or public_reset(record)
                or _shell_or_seed(record, value)
                or (
                    "parent_session" in value and record.to_tree()["kind"] == CHILD_KIND
                )
                for record in entries(storage, cid).values()
                # A fresh fork's inherited entries are its parent's history.
                if record.to_tree()["conversationId"] == cid
            )
            or tasks(storage, value["conversation"])
        ):
            raise DurableProductError("incompatible")
    else:
        bound_seed(storage, value)

    if "latest_generation" in value:
        if "initial_request_id" in value:
            raise DurableProductError("incompatible")
        _latest_run(storage, value, initial)


def _shell_or_seed(record: object, value: Tree) -> bool:
    """A terminal shell line's record (DE44zl), which may precede the
    first input as Pi's ``recordBashResult`` may, and a migrated store's
    seed that the first such record wrote (an unseeded store's first
    write is its seed, DE41). Each run derives its context from the
    entries, so the first run's request carries them."""
    from pipy_harness.native.local_shell_record import shell_line_record

    tree = cast(Tree, cast(Any, record).to_tree())
    if tree.get("kind") == SEED_KIND:
        return value.get("legacy_seed") == tree.get("id")
    try:
        return shell_line_record(tree) is not None
    except ValueError:
        return False


def display_only(record: object) -> bool:
    """A host's display-only entry: its own kind and data, nothing else
    (also a ``pipy.custom-entry``, DE44zi).

    No model message, context edit, head or task owner, so no run's
    context or attribution depends on it.
    """
    from .custom_messages import custom_entry_row

    tree = cast(Tree, cast(Any, record).to_tree())
    kind = tree.get("kind")
    # A command's ``ctx.append_entry`` (DE44zi) is one too.
    return custom_entry_row(tree) or (
        type(kind) is str
        and not kind.startswith(("pi.", "pipy."))
        and set(tree) <= {"id", "conversationId", "kind", "data"}
    )


def public_reset(record: object) -> bool:
    """A public reset (DE30a/DE30f): a ``pi.reset`` whose head is itself,
    plain or with one handoff message. It starts a context and owns no
    task, so it may precede the first input (Pi admits a reset at any
    time; a fresh fork may start with one)."""
    tree = cast(Tree, cast(Any, record).to_tree())
    return (
        tree.get("kind") == "pi.reset"
        and tree.get("head") == tree.get("id")
        and set(tree) <= {"id", "conversationId", "kind", "head", "model"}
    )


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
    template = template_for(value, latest)
    system = run_system(storage, value["conversation"], latest)
    if system is not None:
        # A continue keeps the system record of the run it continues (DE44zc).
        decoded = decode_canonical(template)
        if type(decoded) is not AgentProviderRequestSnapshot:
            raise DurableProductError("incompatible")
        template = encode_canonical(with_system(decoded, system))
    validate_generation(cast(Tree, root.to_tree()), value, template)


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
        or not _controller(storage, cid, generation, run.get("taskId"))
        or type(run.get("active")) is not bool
        or type(run.get("inputs")) is not list
        or not run["inputs"]
    ):
        raise DurableProductError("incompatible")
    return run


def _controller(storage: Storage, cid: int, run_id: int, task_id: object) -> bool:
    """The run's own generation, or a retry Pi ``handOver`` gave it to."""
    if task_id == run_id:
        return True
    if type(task_id) is not int:
        return False
    link = peek_document(storage, RETRY_RUN, cid, key=str(task_id))
    return link is not None and link["value"].get("runId") == run_id


def generation_run(storage: Storage, value: Tree, task_id: int) -> int | None:
    """The run a product generation works for (DE19c), if it has one.

    A run's own generation names it; a retry generation's link names the
    run of the generation it retries. Stores from before DE18b have no runs.
    """
    cid = value["conversation"]
    if peek_document(storage, RUN, cid, key=str(task_id)) is not None:
        run_membership(storage, cid, task_id)
        return task_id
    link = peek_document(storage, RETRY_RUN, cid, key=str(task_id))
    if link is None:
        return None
    run_id = link["value"].get("runId")
    if type(run_id) is not int:
        raise DurableProductError("incompatible")
    run_membership(storage, cid, run_id)
    return run_id


def run_seed(
    storage: Storage, value: Tree, run_id: int
) -> AgentProviderRequestSnapshot:
    """The validated request a run's generation started from."""
    if run_id == value["initial_generation"]:
        return bound_seed(storage, value)
    run = run_membership(storage, value["conversation"], run_id)
    first = storage.submission(SubmissionId(safe_integer(run["inputs"][0])))
    fields = {} if first is None else first.to_tree()
    if (fields.get("runId"), fields.get("conversationId")) != (
        run_id,
        value["conversation"],
    ) or "entry" not in fields:
        raise DurableProductError("incompatible")
    _opener(storage, value["conversation"], run, safe_integer(fields["entry"]))
    return bound_seed(
        storage,
        {**value, "initial_generation": run_id, "initial_entry": fields["entry"]},
        boundary=True,
    )


def run_boundary(storage: Storage, cid: int, run_id: int) -> int:
    """A run's committed placement boundary: its newest entry (DE19c).

    A run that ended since DE19c recorded it (``end``). Otherwise it is
    the newest of its placed inputs' entries and the entries its
    generation and that generation's tool tasks appended, leaving out what
    the generation placed for anyone else (writes and later runs' inputs at
    its final boundary, a queued reset after tools). Retry generations'
    entries are not part of the boundary; their chain owns them.
    """
    run = run_membership(storage, cid, run_id)
    if run["active"] is False and "end" in run:
        # Recorded when the run ended, before that commit placed anything
        # for others.
        return safe_integer(run["end"])
    inputs = set(run["inputs"])
    own: set[int] = set()
    foreign: set[int] = set()
    cursor = None
    while True:
        page = storage.scan_submissions(
            SubmissionQuery({"conversationId": cid}), 128, cursor
        )
        for record in page.items:
            fields = record.to_tree()
            if "entry" in fields:
                (own if record.id in inputs else foreign).add(
                    safe_integer(fields["entry"])
                )
        cursor = page.next
        if cursor is None:
            break
    owners = {run_id} | {
        row["id"] for row in tasks(storage, cid) if row.get("owner") == run_id
    }
    candidates = {safe_integer(run["first"]), *own}
    for eid, entry in entries(storage, cid).items():
        if eid not in foreign and entry.to_tree().get("byTaskId") in owners:
            candidates.add(eid)
    return max(candidates)


def retry_link(storage: Storage, value: Tree, source: int, new_id: int) -> Tree | None:
    """The run link a generation retry of ``source`` stores (DE19c)."""
    cid = value["conversation"]
    run_id = generation_run(storage, value, source)
    if run_id is None:
        return None
    saved = peek_document(storage, RETRY_RUN, cid, key=str(source))
    if saved is not None:
        base = cast(Tree, saved["value"])
        return {
            "runId": run_id,
            "source": source,
            "boundary": base["boundary"],
            "chain": [*base["chain"], new_id],
        }
    if source != run_id:
        raise DurableProductError("incompatible")
    return {
        "runId": run_id,
        "source": source,
        "boundary": run_boundary(storage, cid, run_id),
        "chain": [new_id],
    }


def link_retry(
    tx: SyncTx, storage: Storage, value: Tree, source: int, new_id: int
) -> None:
    """Store the retry's run link in its audit commit; hand over an active run.

    Pi ``handOver`` moves an active run's control to the successor, which
    then settles its inputs. A run that already ended keeps its receipts.
    """
    link = retry_link(storage, value, source, new_id)
    if link is None:
        return
    cid = value["conversation"]
    draft = tx.doc(RETRY_RUN, conversation_id=cid, key=str(new_id), seed=None)
    if draft:
        raise DurableProductError("incompatible")
    draft.update(link)
    run = tx.doc(RUN, conversation_id=cid, key=str(link["runId"]), seed=None)
    if run["active"] is True:
        if run["taskId"] != source:
            raise DurableProductError("incompatible")
        run["taskId"] = new_id


def link_legacy_retries(tx: SyncTx, storage: Storage, value: Tree) -> None:
    """Link the generation retries a store kept from before DE19c.

    Such retries could only follow the initial run while it was the latest
    one, so their validated audit edges name that run. An active run is
    handed to the newest live retry, or ended from the newest retry's
    outcome when every retry ended.
    """
    if "latest_generation" not in value or value["initial_generation"] is None:
        return
    cid = value["conversation"]
    initial = value["initial_generation"]
    edges = retry_edges(storage, value, legacy=True)
    pending = sorted(
        new_id
        for new_id in edges
        if peek_document(storage, RETRY_RUN, cid, key=str(new_id)) is None
    )
    if not pending:
        return
    if value["latest_generation"] != initial:
        raise DurableProductError("incompatible")
    links: dict[int, Tree] = {}
    boundary = run_boundary(storage, cid, initial)
    for new_id in pending:
        source = edges[new_id][0]
        chain = [new_id] if source == initial else [*links[source]["chain"], new_id]
        links[new_id] = {
            "runId": initial,
            "source": source,
            "boundary": boundary,
            "chain": chain,
        }
        tx.doc(RETRY_RUN, conversation_id=cid, key=str(new_id), seed=None).update(
            links[new_id]
        )
    run = tx.doc(RUN, conversation_id=cid, key=str(initial), seed=None)
    if run["active"] is not True:
        return
    leaf = pending[-1]
    run["taskId"] = leaf
    row = storage.task(TaskId(leaf))
    state = None if row is None else cast(Tree, row.to_tree())["state"]
    if state is None or state["status"] != "terminal":
        return
    outcome = state["outcome"]
    answer = outcome.get("result", {}).get("entryId")
    attempt: Tree = {"taskId": leaf}
    if outcome["status"] == "completed" and type(answer) is int:
        attempt.update({"status": "done", "answer": answer})
        for sid in list(run["inputs"]):
            tx.settle_submission(sid, {"status": "done", "answer": answer})
        run["active"] = False
    else:
        ending = _stranded_ending(storage, cid, outcome)
        if ending is None:
            return
        reason, detail, settlement = ending
        attempt.update(
            settlement
            or {
                "status": "unanswered",
                "reason": reason,
                **({} if detail is None else {"detail": detail}),
            }
        )
        end_unanswered(
            tx, run, tx.doc(LIVE, conversation_id=cid), reason, detail, settlement
        )
    run["attempts"] = [attempt]


def settle_stranded_run(tx: SyncTx, storage: Storage, value: Tree) -> None:
    """End a latest run whose generation failed before DE19d settled runs.

    Such a store keeps the run active and its inputs placed after a terminal
    failed, faulted, aborted or orphaned generation. Opening it ends the run
    from the committed outcome, as the failure commit now does (without
    afterFailedRun: the queue stays). Only a quiescent store qualifies whose
    retry edges are all linked to other runs (DE19c).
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
    if row is None or row["kind"] != GENERATION_NAME:
        return
    # Only a retry of this run keeps it from being settled here (DE19c). An
    # edge still unlinked is linked (or refused) by the open's next commit,
    # so nothing is settled before that.
    edges = retry_edges(storage, value, legacy=True)
    runs = [audit_run(storage, value, new_id) for new_id in edges]
    if any(run_id is None or run_id == latest for run_id in runs):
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
        != {task, *retry_edges(storage, value, legacy=True)}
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
        and not retry_edges(storage, value, legacy=True)
    ):
        # A failed initial run ends in the adoption commit (DE19d).
        _settle_stranded(tx, storage, cid, task, state["outcome"])
    binding = tx.doc(HEADER)
    del binding["initial_request_id"]
    binding["latest_generation"] = task


def seed(
    template: AgentProviderRequestSnapshot,
    message: AgentUserMessage,
    system: str | None = None,
) -> AgentProviderRequestSnapshot:
    """The request a run starts from: ``template`` with its first input and,
    when its ``before_agent_start`` hooks changed it, the run's own system
    prompt (DE44zc, :func:`with_system`)."""
    template = with_system(template, system)
    return replace(
        template,
        request=replace(
            template.request,
            user_prompt=message.content.value,
            messages=(message,),
        ),
    )


def with_system(
    template: AgentProviderRequestSnapshot, system: str | None
) -> AgentProviderRequestSnapshot:
    """``template`` with a run's system record (DE44zc): the system prompt
    the ordinary loop composes for the run after its ``before_agent_start``
    hooks. ``None``: the run has none, the template's prompt stands."""
    if system is None:
        return template
    return replace(template, request=replace(template.request, system_prompt=system))


def run_system(storage: Storage, cid: int, run_id: int) -> str | None:
    """The system record a run's document keeps (DE44zc), ``None`` without
    one (a run no hook changed, a store from before DE44zc)."""
    saved = peek_document(storage, RUN, cid, key=str(run_id))
    if saved is None or type(saved["value"]) is not dict:
        return None
    system = saved["value"].get("system")
    if system is not None and type(system) is not str:
        raise DurableProductError("incompatible")
    return system


def bound_seed(
    storage: Storage, value: Tree, *, boundary: bool = False
) -> AgentProviderRequestSnapshot:
    from .custom_messages import CUSTOM_MESSAGE_KIND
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
    # entry, in the commit of the generation that ends or continues a run;
    # an idle admission places an extension's custom message (DE44zg).
    own = kind in ("pi.user", CUSTOM_MESSAGE_KIND) or (
        boundary and type(kind) is str and not kind.startswith("pi.")
    )
    placed_by = entry.get("byTaskId")
    if placed_by is not None and boundary:
        owner = storage.task(TaskId(safe_integer(placed_by)))
        # A compaction's idle summary admission runs a boundary too (DE29c).
        if (
            owner is None
            or owner.to_tree()["kind"] not in (GENERATION_NAME, "pi.compaction")
            or owner.to_tree()["conversationId"] != value["conversation"]
        ):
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
    template = decode_canonical(template_for(value, value["initial_generation"]))
    if type(template) is not AgentProviderRequestSnapshot:
        raise DurableProductError("incompatible")
    expected = seed(
        template,
        message,
        run_system(storage, value["conversation"], value["initial_generation"]),
    )
    validate_generation(cast(Tree, root.to_tree()), value, encode_canonical(expected))
    return expected


def validate_generation(row: Tree, value: Tree, expected: object) -> None:
    if (
        not generation_row(row)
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


def audit_run(storage: Storage, value: Tree, new_id: int) -> int | None:
    """The run a validated retry edge's link names, ``None`` without a link."""
    saved = peek_document(storage, RETRY_RUN, value["conversation"], key=str(new_id))
    return None if saved is None else cast(int, saved["value"]["runId"])


def retry_edges(
    storage: Storage, value: Tree, *, legacy: bool = False
) -> dict[int, tuple[int, Tree]]:
    """Validate every generation winner, including progressed descendant rows.

    Since DE19c each generation retry carries a run link: the retried
    request is that run's seed, the chain leads back to the run's own
    generation, and the link repeats the source's boundary and chain. An edge
    without a link is from before DE19c and belongs to the initial run; once
    the store has runs, only the open path (``legacy``), which links such
    edges, accepts one. A link without its audit edge refuses too. Missing
    or conflicting evidence refuses.
    """
    cid = value["conversation"]
    seeds: dict[int, object] = {}

    def expected(run_id: int) -> object:
        if run_id not in seeds:
            seeds[run_id] = encode_canonical(run_seed(storage, value, run_id))
        return seeds[run_id]

    result: dict[int, tuple[int, Tree]] = {}
    links: dict[int, Tree | None] = {}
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
            source, audit = _audit(storage, record.id, cid, value, expected, links)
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
    _check_links(storage, value, result, links, legacy=legacy)
    return result


def _every_link_audited(
    storage: Storage, value: Tree, links: dict[int, Tree | None], *, legacy: bool
) -> None:
    """Links and generation edges match one to one (DE19c)."""
    if not legacy and "latest_generation" in value:
        if any(link is None for link in links.values()):
            raise DurableProductError("incompatible")
    linked = {new_id for new_id, link in links.items() if link is not None}
    if _linked_generations(storage, value["conversation"]) != linked:
        raise DurableProductError("incompatible")


def _linked_generations(storage: Storage, cid: int) -> set[int]:
    found: set[int] = set()
    cursor = None
    while True:
        page = storage.scan_documents(
            DocumentQuery(
                {
                    "scope": {"kind": "conversation", "conversationId": cid},
                    "at": "current",
                    "kind": RETRY_RUN.kind,
                }
            ),
            128,
            cursor,
        )
        for record in page.items:
            key = record.to_tree().get("key")
            try:
                found.add(int(key) if type(key) is str else -1)
            except ValueError:
                raise DurableProductError("incompatible") from None
        cursor = page.next
        if cursor is None:
            return found


def _check_links(
    storage: Storage,
    value: Tree,
    result: dict[int, tuple[int, Tree]],
    links: dict[int, Tree | None],
    *,
    legacy: bool,
) -> None:
    """Each edge's link repeats its source's run, boundary and chain."""
    _every_link_audited(storage, value, links, legacy=legacy)
    boundaries: dict[int, int] = {}
    for child, (origin, _) in result.items():
        link = links[child]
        root = value["initial_generation"] if link is None else link["runId"]
        if origin in result:
            before = links[origin]
            if (before is None) != (link is None) or (
                link is not None
                and before is not None
                and (
                    link["runId"] != before["runId"]
                    or link["boundary"] != before["boundary"]
                    or link["chain"] != [*before["chain"], child]
                )
            ):
                raise DurableProductError("incompatible")
        elif origin != root:
            raise DurableProductError("incompatible")
        elif link is not None:
            if root not in boundaries:
                boundaries[root] = run_boundary(storage, value["conversation"], root)
            if link["chain"] != [child] or link["boundary"] != boundaries[root]:
                raise DurableProductError("incompatible")
        seen: set[int] = set()
        while child != root:
            if child in seen or child not in result:
                raise DurableProductError("incompatible")
            seen.add(child)
            child = result[child][0]


def _link(storage: Storage, cid: int, source: int, new_id: int) -> Tree | None:
    saved = peek_document(storage, RETRY_RUN, cid, key=str(new_id))
    if saved is None:
        return None
    link = saved["value"]
    if (
        type(link) is not dict
        or set(link) != {"runId", "source", "boundary", "chain"}
        or link["source"] != source
        or type(link["runId"]) is not int
        or type(link["boundary"]) is not int
        or type(link["chain"]) is not list
    ):
        raise DurableProductError("incompatible")
    return cast(Tree, link)


def _audit(
    storage: Storage,
    record_id: int,
    cid: int,
    value: Tree,
    expected: Any,
    links: dict[int, Tree | None],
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
        link = _link(storage, cid, source["id"], audit["new_task_id"])
        links[audit["new_task_id"]] = link
        if link is None and value["initial_generation"] is None:
            # An unlinked edge names the initial run; before any input only
            # continue runs exist, and DE11 retries none of them.
            raise DurableProductError("incompatible")
        seed = expected(value["initial_generation"] if link is None else link["runId"])
        validate_generation(source, value, seed)
        validate_generation(cast(Tree, new.to_tree()), value, seed)
        if OwnedJson(proposal["new_request"]) != OwnedJson(seed):
            raise DurableProductError("incompatible")
    return source, cast(Tree, audit)


def select_run(
    storage: Storage,
    value: Tree,
    selection: DurableRunSelection | None,
    *,
    legacy: bool = False,
) -> Tree:
    from .inspection_read import peek_document
    from .records import TaskId

    if value["initial_generation"] is None and "latest_generation" not in value:
        raise DurableProductError("no_input")
    edges = retry_edges(storage, value, legacy=legacy)
    if selection is None:
        task_id = safe_integer(
            value.get("latest_generation", value["initial_generation"])
        )
        # A retry needs its explicit selection; a run admitted after every
        # retry is the latest one (DE19c).
        if any(new_id > task_id for new_id in edges):
            raise DurableProductError("selection_required")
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
