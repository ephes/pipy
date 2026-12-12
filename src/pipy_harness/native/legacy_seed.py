"""Imported native history as the model context of a migrated store (DE41).

An activated store holds its native tree only as staged rows. Its first
admission appends one seed entry (``SEED_KIND``): the active branch's
messages as ``build_coding_context`` projects them for the ordinary loop,
with the system messages at their anchors, and in its data the compaction
summary the ordinary loop appends to its system prompt. Before that entry
is written, :func:`legacy_seed` proves it: durable preparation of the seed
plus a new user message (``generation.context_request``) must give the
messages, system anchors and system prompt the ordinary request builder
gives for the same tree, after the provider projection both share. A tree
that cannot be represented this way is refused with a fixed reason and
nothing is written.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from typing import Any, cast

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentMessage,
    AgentSystemMessage,
    AgentToolDeclaration,
    AgentToolResultMessage,
    AgentTranscriptMessage,
    AgentUserMessage,
    provider_replay_messages,
)
from pipy_harness.native.agent.request import AgentProviderRequestSnapshot
from pipy_harness.native.agent.system_messages import (
    current_tools,
    remap_system_messages,
    replayed_system_prompt,
    tool_declaration,
)
from pipy_harness.native.durable.canonical_codec import (
    decode_canonical,
    encode_canonical,
)
from pipy_harness.native.durable.codec import OwnedJson
from pipy_harness.native.durable.generation import (
    GenerationError,
    context_request,
    message_entry,
)
from pipy_harness.native.durable.legacy_import import CHILD_KIND, SEED_KIND, read_import
from pipy_harness.native.durable.product_values import (
    IMPORTED_DIFFERENT,
    IMPORTED_OPEN_CALL,
    IMPORTED_TOOLS,
    IMPORTED_UNENCODABLE,
    IMPORTED_UNREADABLE,
    IMPORTED_UNREPLAYABLE,
    IMPORTED_UNSENDABLE,
)
from pipy_harness.native.durable.records import ConversationId, EntryId, EntryRecord
from pipy_harness.native.durable.storage import Storage
from pipy_harness.native.models import ProviderRequest, ProviderSystemMessage
from pipy_harness.native.session_tree import (
    CodingSessionTreeContext,
    NativeSessionTree,
    _decode_file_entries_strict,
)

Tree = dict[str, Any]

# The refusal reasons live beside the product error that carries them.
UNREADABLE = IMPORTED_UNREADABLE
UNREPLAYABLE = IMPORTED_UNREPLAYABLE
UNENCODABLE = IMPORTED_UNENCODABLE
OPEN_CALL = IMPORTED_OPEN_CALL
TOOLS = IMPORTED_TOOLS
UNSENDABLE = IMPORTED_UNSENDABLE
DIFFERENT = IMPORTED_DIFFERENT

# The user message the proof appends; any text gives the same comparison.
PROBE = AgentUserMessage(content=ProductContent("probe"))


class SeedRefused(Exception):
    """The imported history cannot seed a durable context; ``reason`` says why."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _strict_tree(raw: bytes) -> NativeSessionTree:
    header, entries = _decode_file_entries_strict(raw.decode("utf-8"))
    tree = NativeSessionTree(header=header, path=None, persist=False)
    tree._load_entries(entries)
    return tree


def _imported_tree(storage: Storage) -> tuple[Tree, NativeSessionTree]:
    """The staged tree as ``NativeSessionTree.open`` reads it (stored leaf)."""
    try:
        record, lines = read_import(storage)
        data = "\n".join([record["header"], *(line for _, line in lines), ""]).encode()
        if (
            record.get("size") != len(data)
            or record.get("sha256") != hashlib.sha256(data).hexdigest()
        ):
            raise SeedRefused(UNREADABLE)
        return record, _strict_tree(data)
    except SeedRefused:
        raise
    except Exception:  # noqa: BLE001 - damage of any kind refuses, payload-free
        raise SeedRefused(UNREADABLE) from None


def transcript(context: CodingSessionTreeContext) -> list[AgentTranscriptMessage]:
    """The coding messages with each system anchor before its position."""
    ordered: list[AgentTranscriptMessage] = []
    anchors = list(context.system_anchors)
    for position, message in enumerate(context.messages):
        ordered.extend(m for p, m in anchors if p == position)
        ordered.append(message)
    ordered.extend(m for p, m in anchors if p >= len(context.messages))
    return ordered


def open_call(messages: tuple[AgentMessage, ...]) -> bool:
    """Whether a replayed assistant's call lacks its result right after it."""
    replayed = provider_replay_messages(messages)
    for index, message in enumerate(replayed):
        if type(message) is not AgentAssistantMessage or not message.tool_calls:
            continue
        following = replayed[index + 1 : index + 1 + len(message.tool_calls)]
        if len(following) != len(message.tool_calls) or any(
            type(result) is not AgentToolResultMessage
            or result.provider_correlation_id != call.provider_correlation_id
            for call, result in zip(message.tool_calls, following, strict=True)
        ):
            return True
    return False


def ordinary_request(
    context: CodingSessionTreeContext, user: AgentUserMessage, base: ProviderRequest
) -> ProviderRequest:
    """What the ordinary loop sends after reopening the tree and typing ``user``.

    ``loop_step._request_values`` for a first turn without a forced prompt:
    the persisted coding messages plus the accepted user message, the
    transcript's system messages at their anchors, the replayed prompt (or
    ``base``'s) and the compaction summary suffix. The shared provider
    projection then drops stopped assistants and remaps the anchors.
    """
    anchors = tuple(ProviderSystemMessage(p, m) for p, m in context.system_anchors)
    suffix = "" if context.prior_summary is None else "\n\n" + context.prior_summary
    return replace(
        base,
        system_prompt=replayed_system_prompt(anchors, base.system_prompt) + suffix,
        messages=(*context.messages, user),
        system_messages=anchors,
    )


def provider_view(
    request: ProviderRequest,
) -> tuple[str, tuple[AgentMessage, ...], tuple[ProviderSystemMessage, ...]]:
    """Prompt, messages and anchors as ``materialize_provider_request`` sends them."""
    messages = request.messages
    replayed = provider_replay_messages(messages)
    anchors = request.system_messages
    if replayed is not messages and anchors:
        kept = {id(message) for message in replayed}
        anchors = remap_system_messages(anchors, [id(m) in kept for m in messages])
    return request.system_prompt, tuple(replayed), tuple(anchors)


def adopted_authority(
    request: ProviderRequest, system: Iterable[AgentSystemMessage]
) -> ProviderRequest:
    """An agent-bound store's seed authority (DE44r): ``request``'s tools
    that the imported branch's ``system`` messages declare, in their
    replay order.

    The agent adopts the imported sections and declarations: its first
    preparation plans its own sections and tools against them (Pi
    ``planSystemEntries``), declaring the tools the branch lacks as the
    ordinary loop declares them at its next turn. It removes no imported
    declaration it did not authorize, so every imported declaration must
    be one of ``request``'s (:func:`unadoptable_tools`)."""
    hidden = {*request.hidden_tool_names, *request.undeclared_tool_names}
    by_name = {tool.name: tool for tool in request.available_tools}
    declared = current_tools(system)
    kept = [
        by_name[tool.name]
        for tool in declared
        if tool.name in by_name and tool.name not in hidden
    ]
    rest = [tool for tool in request.available_tools if tool.name in hidden]
    return replace(request, available_tools=(*kept, *rest))


def adopted(
    request: ProviderRequest, system: Sequence[AgentSystemMessage]
) -> tuple[ProviderRequest, tuple[AgentToolDeclaration, ...]]:
    """The authority and the historical declarations an agent-bound run's
    proof uses over a branch with ``system`` messages (DE44r): the
    :func:`adopted_authority`, and ``request``'s declarations, which a
    declaration the branch removed again may be. Without system messages
    ``request`` and no historical declarations stand."""
    if not system:
        return request, ()
    return adopted_authority(request, system), tuple(
        map(tool_declaration, request.available_tools)
    )


def unadoptable_tools(
    request: ProviderRequest, system: Iterable[AgentSystemMessage]
) -> tuple[str, ...]:
    """The tools an imported branch's ``system`` messages declare that
    ``request`` does not authorize with the same declaration, or remove
    that it does not offer, sorted (DE44r; a stage, and a startup
    ``--fork`` of a native tree with an agent, DE44x). The agent's request
    hides an unoffered tool's removal
    (``generation_agent.project_history``), the ordinary loop keeps it."""
    hidden = {*request.hidden_tool_names, *request.undeclared_tool_names}
    authorized = {tool.name: tool_declaration(tool) for tool in request.available_tools}
    system = tuple(system)
    return tuple(
        sorted(
            {
                tool.name
                for message in system
                for tool in message.tools_added
                if tool.name not in hidden and authorized.get(tool.name) != tool
            }
            | {
                name
                for message in system
                for name in message.tools_removed
                if name not in authorized
            }
        )
    )


def tree_context(
    tree: NativeSessionTree,
) -> tuple[list[Tree], CodingSessionTreeContext]:
    """The canonical messages of a native tree's active branch as the
    ordinary loop projects them, with that projection, or
    :class:`SeedRefused`. A migration's seed (DE41) and a durable child of
    the tree (DE44q) start from them."""
    try:
        context = tree.build_coding_context()
    except Exception:  # noqa: BLE001 - e.g. a branch summary too long to project
        raise SeedRefused(UNREPLAYABLE) from None
    messages = transcript(context)
    try:
        model = [encode_canonical(message) for message in messages]
        decoded = [decode_canonical(item) for item in model]
        # ``repr`` also compares the turn metadata equality ignores (usage,
        # provider, model, api), which provider projections may read.
        lossless = decoded == messages and repr(decoded) == repr(messages)
    except Exception:  # noqa: BLE001 - a value the canonical codec refuses
        lossless = False
    if not lossless:
        raise SeedRefused(UNENCODABLE)
    if open_call(context.messages):
        raise SeedRefused(OPEN_CALL)
    return model, context


def same_request(durable: ProviderRequest, expected: ProviderRequest) -> bool:
    """Whether both requests send the same prompt, messages and anchors
    after the provider projection."""
    return OwnedJson(canonical_view(durable)) == OwnedJson(canonical_view(expected))


def seed_draft(storage: Storage) -> tuple[Tree, CodingSessionTreeContext]:
    """The seed entry draft of the store's imported branch and the branch's
    coding context, or :class:`SeedRefused` when the branch does not
    replay, encode or answer. Its request is proven by :func:`legacy_seed`."""
    record, tree = _imported_tree(storage)
    model, context = tree_context(tree)
    data: Tree = {"source": record["sha256"], "leaf": tree.leaf_id}
    if context.prior_summary is not None:
        data["summary"] = context.prior_summary
    return {"kind": SEED_KIND, "model": model, "data": data}, context


def legacy_seed(storage: Storage, value: Tree, *, agent: bool = False) -> Tree:
    """The proven seed entry draft of an activated store, or :class:`SeedRefused`.

    ``value`` is the store's product header; its request template supplies
    the prompt and the authorized tools, as for every later run. With an
    ``agent`` (the store continues with the ordinary catalog's agent,
    DE44l) the imported declarations need only be authorized ones
    (:func:`adopted_authority`): the agent declares the rest, and a
    declaration the branch removed again may be any the template
    authorizes, as the run's authority does. The draft is the same either
    way.
    """
    draft, context = seed_draft(storage)
    template = decode_canonical(value["template"])
    assert type(template) is AgentProviderRequestSnapshot
    request = template.request
    historical: tuple[AgentToolDeclaration, ...] = ()
    if agent:
        request, historical = adopted(
            request, [message for _, message in context.system_anchors]
        )
    cid = value["conversation"]
    records = (
        EntryRecord({**draft, "id": 1, "conversationId": cid}),
        EntryRecord({**message_entry(PROBE), "id": 2, "conversationId": cid}),
    )
    try:
        durable = context_request(request, records, historical=historical)
    except GenerationError:
        raise SeedRefused(TOOLS if context.system_anchors else UNSENDABLE) from None
    if not same_request(durable, ordinary_request(context, PROBE, request)):
        raise SeedRefused(DIFFERENT)
    return draft


def imported_transcript(
    storage: Storage,
    value: Tree,
    conversation: int,
    draft: Callable[[], Tree | None],
) -> tuple[AgentTranscriptMessage, ...]:
    """The imported branch ``conversation`` starts with: the messages of
    the store's seed entry when visible from it, or, before the first
    admission wrote it, of ``draft()`` (the proven seed that admission would
    append). Empty for a store without imported history, for one that
    cannot be seeded and for a conversation that does not see the seed.
    Reads only.

    ``value`` is the product header; the product (DE44f, its bound
    conversation) and the passive viewer (DE44j, the conversation it bound
    at open) read through this one function.
    """
    if "parent_session" in value:
        return tuple(message for _, message in child_rows(storage, conversation))
    if "legacy_import" not in value:
        return ()
    seeded = value.get("legacy_seed")
    if seeded is None:
        found = draft()
    else:
        entry = storage.entry(
            EntryId(seeded), conversation_id=ConversationId(conversation)
        )
        found = None if entry is None else cast(Tree, entry.entry.to_tree())
    if found is None or found.get("kind") != SEED_KIND:
        return ()
    return tuple(
        cast(AgentTranscriptMessage, decode_canonical(item)) for item in found["model"]
    )


def child_rows(
    storage: Storage, conversation: int
) -> list[tuple[int, AgentTranscriptMessage]]:
    """A child's copied rows (DE44a2, DE44q) with their entry IDs, without
    the prompt-section rows: as its parent's ``pi.system`` entries, they are
    prompt state, not listed messages."""
    from .durable.inspection_read import entries

    rows = []
    for key, record in sorted(entries(storage, conversation).items()):
        row = cast(Tree, record.to_tree())
        if row["kind"] == CHILD_KIND:
            message = decode_canonical(row["model"][0])
            if type(message) is not AgentSystemMessage:
                rows.append((key, cast(AgentTranscriptMessage, message)))
    return rows


def canonical_view(request: ProviderRequest) -> Tree:
    prompt, messages, anchors = provider_view(request)
    return {
        "prompt": prompt,
        "messages": [encode_canonical(m) for m in messages],
        "anchors": [
            [anchor.position, encode_canonical(anchor.message)] for anchor in anchors
        ],
    }


__all__ = [
    "PROBE",
    "SeedRefused",
    "adopted",
    "adopted_authority",
    "canonical_view",
    "imported_transcript",
    "legacy_seed",
    "open_call",
    "ordinary_request",
    "provider_view",
    "seed_draft",
    "transcript",
    "unadoptable_tools",
]
