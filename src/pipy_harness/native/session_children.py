"""Build an ordinary session's child from its parent's context (DE44q).

A child starts with its parent's context at the fork point, as a Pi durable
1.5.0 fork does (``harness/context.ts``: a fork at an entry starts with
``context({at})``): the messages the parent's next request would carry,
in order, each as one copied row (``CHILD_KIND``) with a fresh local ID.
Tool calls keep their results; a call the fork point cuts off gets Pi's
synthesized error result; a compaction contributes its summary and the
entries it keeps; a migrated store contributes its imported branch and an
agent its prompt-section rows (system messages). The compaction summary a
migrated branch appends to the system prompt rides the first row. Before
anything is published the child's request for one more input is proven
equal to the parent's; a context that cannot be copied so refuses
``not_supported``. Task identities, receipts, usage, queued input and a
JSONL source's labels belong to the parent and are not copied.

Tools (DE44i with DE44a2): a child binds the tools of the binding that
creates it, which for a fork or clone are its parent's (the same
registrations, so the same catalog and template), and always stores the
ordinary tool stops (``pipy.tool-stops``): a fork or clone copies its
parent's document value unchanged, a store without one (only a store with
no tools can be opened without it) gives the ordinary value, as every store
the ordinary binding creates has.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any, cast

from .agent.messages import (
    AgentSystemMessage,
    AgentToolDeclaration,
    AgentUserMessage,
)
from .agent.request import AgentProviderRequestSnapshot
from .durable.canonical_codec import decode_canonical, encode_canonical
from .durable.context import (
    ContextBounds,
    ContextView,
    derive_context,
    imported_order,
)
from .durable.generation import GenerationError, context_request, message_entry
from .durable.generation_agent import AgentSource
from .durable.inbox import INBOX
from .durable.inspection_read import entries, peek_document, tasks
from .durable.legacy_import import CHILD_KIND, legacy_summary
from .durable.product_activity import require_binding
from .durable.product_binding import header
from .durable.product_settings import SETTINGS
from .durable.product_values import (
    IMPORTED_TOOLS,
    DurableProductError,
    DurableProviderProfile,
)
from .durable.records import EntryRecord
from .durable.recovery_catalog import HEADER
from .durable.session_core import SyncTx
from .durable.storage import Storage
from .durable.tool_execution import ToolRegistration
from .durable.tool_history import ORDER_DOC
from .durable.tool_stops import stored, write_stops
from .models import ProviderRequest
from .session_discovery import SessionCandidate, create_session_store, new_store_path
from .session_selection import Selection

Tree = dict[str, Any]
# The parent's request under an authority and its historical declarations.
Expect = Callable[[ProviderRequest, tuple[AgentToolDeclaration, ...]], ProviderRequest]


@dataclass(frozen=True)
class Branch:
    parent: Path
    name: str | None
    # The parent's context messages at the fork point (canonical trees).
    messages: tuple[Any, ...]
    # The parent's ``pipy.tool-stops`` value (``None``: it has none).
    stops: dict[str, Any] | None = None
    # A migrated branch's compaction summary (the system prompt suffix).
    summary: str | None = None
    # The parent's request for one more input under a request template.
    expect: Expect | None = field(default=None, compare=False)
    # Whether the parent runs with an agent, which adopts the branch's
    # system messages (DE44r): the proofs use its authority, with the
    # declarations the parent's earlier catalogs authorized (``historical``).
    agent: bool = False
    historical: tuple[AgentToolDeclaration, ...] = ()
    # Whether the parent's history makes it continue with the history
    # agent (``_system_rows``): the child is marked to do the same.
    history_agent: bool = False
    # A native tree's branch (startup ``--fork``): with an agent its
    # imported declarations must be authorized, as a stage's (DE44x).
    native: bool = False
    # Whether the context is imported native history, whose system
    # messages stay in place (``context.imported_order``): the child's
    # first row is marked, so the child keeps the order (DE44x).
    imported: bool = False

    def rows(self) -> list[Tree]:
        rows: list[Tree] = [
            {"kind": CHILD_KIND, "model": [message]} for message in self.messages
        ]
        if self.summary is not None:
            if not rows:
                raise DurableProductError("not_supported")
            rows[0]["data"] = {"summary": self.summary}
        if self.imported and rows:
            rows[0].setdefault("data", {})["imported"] = True
        return rows

    def write(self, tx: SyncTx) -> None:
        binding = tx.doc(HEADER)
        binding["parent_session"] = str(self.parent)
        if self.name:
            binding["session_name"] = self.name
        if self.history_agent:
            binding["history_agent"] = True
        cid = binding["conversation"]
        rows = self.rows()
        template = cast(Tree, binding.snapshot().thaw())["template"]
        self._prove(decode_canonical(template), rows, cid)
        for row in rows:
            tx.append_entry(cid, row)

    def _prove(self, template: object, rows: list[Tree], cid: int) -> None:
        """The child's request for one more input must be the parent's
        (both under the child's template); else nothing is published."""
        from .legacy_seed import same_request

        assert isinstance(template, AgentProviderRequestSnapshot)
        request = template.request
        historical: tuple[AgentToolDeclaration, ...] = ()
        if self.agent:
            from .legacy_seed import adopted, unadoptable_tools

            system = [
                message
                for message in map(decode_canonical, self.messages)
                if type(message) is AgentSystemMessage
            ]
            if self.native and unadoptable_tools(request, system):
                # The agent removes no imported declaration its binding
                # does not authorize and hides an unoffered tool's removal;
                # the ordinary loop on the fork would do neither.
                raise DurableProductError("imported_history", reason=IMPORTED_TOOLS)
            request, historical = adopted(request, system)
            historical = (*historical, *self.historical)
            # The agent's request hides what the copied system messages
            # declare or remove and its catalog does not offer
            # (``generation_agent.project_history``), in parent and child.
            # A native source refused them above.
            offered = {tool.name for tool in template.request.available_tools}
            gone = [
                name
                for message in system
                for name in (
                    *(tool.name for tool in message.tools_added),
                    *message.tools_removed,
                )
                if name not in offered
            ]
            if gone:
                hidden = dict.fromkeys((*request.hidden_tool_names, *gone))
                request = replace(request, hidden_tool_names=tuple(hidden))
        records = [
            EntryRecord({**row, "id": index, "conversationId": cid})
            for index, row in enumerate(rows, 1)
        ]
        records.append(_probe(cid, len(records)))
        try:
            child = context_request(request, tuple(records), historical=historical)
            same = self.expect is None or same_request(
                child, self.expect(request, historical)
            )
        except GenerationError:
            same = False
        if not same:
            raise DurableProductError("not_supported")


def _probe(cid: int, tail: int) -> EntryRecord:
    from .legacy_seed import PROBE

    return EntryRecord({**message_entry(PROBE), "id": tail + 1, "conversationId": cid})


def _visible(storage: Storage, cid: int, at: int | None) -> list[EntryRecord]:
    records = entries(storage, cid)
    if at is not None and at not in records:
        raise DurableProductError("invalid_request")
    return [
        record for key, record in sorted(records.items()) if at is None or key <= at
    ]


def _derive(records: list[EntryRecord], rounds: dict[int, list[int]]) -> ContextView:
    """The context the parent's generation derives over ``records``
    (``generation._history`` without a retry cut)."""
    if not records:
        return derive_context(None, ())
    head = next((r for r in reversed(records) if "head" in r.to_tree()), None)
    start = None if head is None else head.to_tree().get("head")
    scanned = [r for r in records if start is None or r.id >= cast(int, start)]
    return derive_context(ContextBounds(head, records[-1].id), scanned, rounds)


def read_branch(
    storage: Storage,
    value: dict[str, Any],
    at: int | None,
    *,
    agent: bool | None = None,
) -> Branch:
    """The parent's context at ``at`` (``None``: its leaf); ``agent`` when
    the parent runs with one (DE44r: its seed adopts the imported
    declarations, and the child binds the agent as well). ``None`` (a
    startup ``--fork``): as the ordinary routes open the parent without
    extension or MCP tools, with the history agent when its history
    carries system messages."""
    from pipy_harness.durable_product_store import system_rows

    from .durable.catalog_rebinding import earlier_declarations

    cid = value["conversation"]
    inbox = peek_document(storage, INBOX, cid)
    if (inbox and inbox["value"]["items"]) or any(
        task["state"]["status"] != "terminal" for task in tasks(storage)
    ):
        raise DurableProductError("busy")
    records = _visible(storage, cid, at)
    history_agent = system_rows(storage, value)
    if agent is None:
        agent = history_agent
    if "legacy_import" in value and value.get("legacy_seed") is None:
        # Before its first admission a migrated store's context is the
        # proven seed that admission would append (DE41).
        from .legacy_seed import SeedRefused, legacy_seed

        try:
            draft = legacy_seed(storage, value, agent=agent)
        except SeedRefused:
            raise DurableProductError("not_supported") from None
        tail = records[-1].id if records else 0
        records.append(EntryRecord({**draft, "id": tail + 1, "conversationId": cid}))
    order = peek_document(storage, ORDER_DOC, cid)
    rounds = {
        int(key): ids
        for key, ids in (order["value"]["rounds"] if order else {}).items()
    }
    try:
        view = _derive(records, rounds)
    except ValueError:
        raise DurableProductError("not_supported") from None
    suffix = legacy_summary(view)
    probe = _probe(cid, records[-1].id if records else 0)
    return Branch(
        Path(value["path"]),
        value.get("session_name"),
        tuple(encode_canonical(message) for message in view.messages),
        stored(storage),
        suffix[2:] or None,
        partial(_context_request, records=(*records, probe), rounds=rounds),
        agent,
        earlier_declarations(value),
        history_agent,
        imported=any(imported_order(entry.to_tree()) for entry in view.entries),
    )


def _context_request(
    request: ProviderRequest,
    historical: tuple[AgentToolDeclaration, ...],
    *,
    records: tuple[EntryRecord, ...],
    rounds: dict[int, list[int]],
) -> ProviderRequest:
    return context_request(request, records, rounds, historical)


def _ordinary(
    context: Any, request: ProviderRequest, _historical: object
) -> ProviderRequest:
    """What the ordinary loop sends on a JSONL source for one more input."""
    from .legacy_seed import PROBE, ordinary_request

    return ordinary_request(context, PROBE, request)


def fork_points(storage: Storage, cid: int) -> list[tuple[int, int | None, str]]:
    """Every user message of the conversation that is its entry's only
    model message, with the entry before it: the entries a fork can
    start at (a child includes its fork entry). An extension's custom
    message (DE44zf) and a terminal ``!`` line (DE44zl) are none, as Pi
    forks at user messages only."""
    from .durable.custom_messages import CUSTOM_MESSAGE_KIND
    from .local_shell_record import SHELL_LINE_KIND

    points: list[tuple[int, int | None, str]] = []
    previous: int | None = None
    for key, record in sorted(entries(storage, cid).items()):
        row = record.to_tree()
        model = row.get("model")
        if (
            "head" not in row
            and row.get("kind") not in (CUSTOM_MESSAGE_KIND, SHELL_LINE_KIND)
            and isinstance(model, list)
            and len(model) == 1
        ):
            message = decode_canonical(model[0])
            if type(message) is AgentUserMessage:
                points.append((key, previous, message.content.value))
        previous = key
    return points


def _snapshot(source: SessionCandidate, *, agent: bool) -> Branch:
    """The source's branch for a startup ``--fork``; ``agent`` when the
    child binds one (extension or MCP tools). A child whose copied branch
    carries system messages binds an agent either way (else the history
    agent at its open), which adopts them as a migrated store's seed
    does (DE44x)."""
    if source.kind == "sqlite":
        from pipy_harness.durable_viewer import open_durable_viewer

        workspace = Path(source.cwd)
        with open_durable_viewer(source.path, workspace=workspace) as viewer:

            def read() -> Branch:
                value = header(viewer._storage, viewer.path, workspace)
                require_binding(
                    value, viewer.path, (source.session_id or None, source.generation)
                )
                return read_branch(viewer._storage, value, None, agent=agent or None)

            return viewer._stable(read)  # type: ignore[no-any-return]
    from .legacy_seed import SeedRefused, _strict_tree, tree_context
    from .session_migration import read_locked_source
    from .session_routes import admit_legacy_writer
    from .session_writer_fence import claim_identity

    with claim_identity(source.session_id, exclusive=True):
        admit_legacy_writer(source.session_id, source.path.resolve())
        snapshot = read_locked_source(source.path)
        if snapshot.identity != source.session_id or snapshot.cwd != source.cwd:
            raise DurableProductError("stale")
        tree = _strict_tree(snapshot.raw)
        try:
            models, context = tree_context(tree)
        except SeedRefused:
            raise DurableProductError("not_supported") from None
        system = bool(context.system_anchors)
        return Branch(
            source.path.resolve(),
            tree.name,
            tuple(models),
            summary=context.prior_summary,
            expect=partial(_ordinary, context),
            # A child with copied system messages binds an agent: the
            # creating binding's, or the history agent at its open.
            agent=system,
            history_agent=system,
            native=True,
            imported=True,
        )


def child_selection(bucket: Path, workspace: Path) -> Selection:
    sid = uuid.uuid4().hex
    return Selection(
        "fork", "sqlite", bucket, workspace, sid, new_store_path(bucket, sid)
    )


def publish(
    selection: Selection,
    profile: DurableProviderProfile,
    *,
    tools: Mapping[str, ToolRegistration] | None,
    template: AgentProviderRequestSnapshot | None = None,
    system_prompt: str = "",
    name: str | None = None,
    branch: Branch | None = None,
    agent: AgentSource | None = None,
    settings: Mapping[str, Any] | None = None,
) -> None:
    """Snapshot an unopened fork source or use a branch from its writer.

    The child binds ``tools`` (``None``: the built-in tools) and the
    extension and MCP tools of ``agent`` (DE44l), and stores
    the branch's tool stops, or the ordinary ones without a branch or when
    the branch's parent has none (see the module docstring). ``settings``
    are the stored product settings it takes over from a live source."""
    if selection.source is not None:
        branch = _snapshot(selection.source, agent=agent is not None)
    assert selection.session_id is not None and selection.path is not None
    stops = None if branch is None else branch.stops

    def initialize(tx: SyncTx) -> None:
        write_stops(tx, stops)
        if branch is not None:
            branch.write(tx)
        if name is not None:
            set_name(tx.doc(HEADER), name)
        if settings:
            tx.doc(SETTINGS).update(settings)

    create_session_store(
        selection.bucket,
        selection.session_id,
        workspace=selection.workspace,
        profile=profile,
        tools=tools,
        path=selection.path,
        request_template=template,
        system_prompt=system_prompt,
        initialize=initialize,
        agent=agent,
    )


def set_name(binding: Any, name: str) -> None:
    from .session_tree import NativeSessionTree

    binding["session_name"] = name.strip()[: NativeSessionTree.MAX_NAME_LENGTH]


def publish_startup(
    selection: Selection,
    profile: DurableProviderProfile,
    prompt: str,
    name: str | None,
    tools: Mapping[str, ToolRegistration] | None,
    agent: AgentSource | None = None,
) -> None:
    """A startup ``new`` or ``--fork`` store: the CLI's tools and system
    prompt (the template advertises the tools, DE44i), with the extension
    and MCP tools of ``agent`` (DE44l)."""
    publish(
        selection, profile, tools=tools, system_prompt=prompt, name=name, agent=agent
    )
