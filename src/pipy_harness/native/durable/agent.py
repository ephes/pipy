"""Per-conversation agent configuration (DE21b, Pi ``harness/agent.ts``).

A conversation's agent is stored in its ``pi.agent`` document: the model and
thinking level, the selected extensions, the enabled tools (``tools``), the
tools offered to the model (``modelTools``), instructions, ``cwd``,
``maxTurns`` and ``compaction`` settings (Pi 1.12). The document is rewindable, so a fork starts from the agent at
its fork entry. :func:`resolve_agent` combines the stored state with a
registry snapshot and the resolved host settings:

* extensions: the stored list, or the default selection (the settings'
  ``extensions`` or every installed one) edited by ``add``/``remove``;
  uninstalled names are skipped and come back once installed;
* tools and sections: the selected extensions' in order, a later same name
  replacing an earlier one in place; then each wrapper of the selected
  extensions in order wraps its target, and one that raises or renames drops
  the target and is reported;
* ``tools`` filters what is enabled; ``callers`` decides who may call a
  tool; ``modelTools`` narrows what the model is offered (a list selects
  exactly, ``{remove, add}`` drops names and loads deferred tools in load
  order), never beyond what ``tools`` enables;
* the instructions render last as their own section, unwrapped.

Native task phases read the agent at their registry snapshot; see
``docs/durable-agent.md``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, MutableSequence, Sequence
from dataclasses import dataclass
from typing import Any, Generic, cast

from .agent_settings import Settings
from .documents import Doc, define_doc
from .prompt import PromptSection
from .registry import (
    INSTRUCTIONS_KEY,
    Caller,
    Extension,
    RegistrySnapshot,
    Routing,
    ToolT,
    WrapSection,
    WrapTool,
    check_tool,
)
from .session_core import AsyncTx, SyncTx
from .task_values import identity

Tree = dict[str, Any]
THINKING_LEVELS = ("off", "minimal", "low", "medium", "high", "xhigh")

AGENT_DOC: Doc[Tree] = define_doc(
    "pi.agent",
    1,
    "conversation",
    lambda: {},
    "rewindable",
    "asOf",
    checkpoint_when=lambda _value, _ops, _info: True,
)


class _Unset:
    __slots__ = ()

    def __repr__(self) -> str:
        return "UNSET"


UNSET: Any = _Unset()


@dataclass(frozen=True, slots=True)
class ModelRef:
    provider: str
    model_id: str


@dataclass(frozen=True, slots=True)
class ListEdit:
    """Pi ``{ add, remove }``: names appended to or dropped from a default."""

    add: Sequence[object] | None = None
    remove: Sequence[object] | None = None


@dataclass(frozen=True, slots=True)
class AgentChange:
    """One change to ``pi.agent``: a value replaces, ``None`` clears and
    ``UNSET`` keeps the stored field (Pi ``AgentChange``). Lists take names or
    objects with a ``name``."""

    model: ModelRef | None = UNSET
    thinking_level: str | None = UNSET
    extensions: Sequence[object] | ListEdit | None = UNSET
    tools: Sequence[object] | ListEdit | None = UNSET
    model_tools: Sequence[object] | ListEdit | None = UNSET
    instructions: str | None = UNSET
    cwd: str | None = UNSET
    max_turns: int | None = UNSET
    # Pi ``CompactionSettings`` by its field names: ``enabled``,
    # ``reserveTokens``, ``keepRecentTokens``, ``backgroundTokens`` and
    # ``modelOverrides`` (those by ``provider/modelId``). Replaces the stored
    # settings as a whole; a field given as ``None`` is unset.
    compaction: Mapping[str, object] | None = UNSET


def _name(item: object) -> str:
    """An exact string, or the exact string ``name`` of a non-string object."""
    if isinstance(item, str):
        if type(item) is not str:
            raise TypeError("Agent lists take exact strings")
        return item
    name = getattr(item, "name", None)
    if type(name) is not str:
        raise TypeError("Agent lists take names or objects with a string name")
    return name


def _names(items: object) -> list[str]:
    if type(items) not in (list, tuple):
        raise TypeError("Agent lists take a list or tuple of names")
    return [_name(item) for item in cast(Iterable[object], items)]


def _keys(names: Iterable[str]) -> set[bytes]:
    """Names compared by UTF-16 identity, as Pi compares JavaScript strings."""
    return {identity(name) for name in names}


def _edit(value: object, allowed: tuple[str, ...]) -> object:
    """A list of names, or a ``ListEdit`` of the parts ``allowed`` (in Pi's
    key order)."""

    if type(value) is not ListEdit:
        return _names(value)
    for part in ("add", "remove"):
        if getattr(value, part) is not None and part not in allowed:
            raise TypeError(f"This agent field takes no {part!r} edit")
    if allowed == ("remove",) and value.remove is None:
        raise TypeError("A tools edit needs remove")
    return {
        part: _names(getattr(value, part))
        for part in allowed
        if getattr(value, part) is not None
    }


def _model(model: object) -> object:
    if model is UNSET or model is None:
        return model
    if (
        type(model) is not ModelRef
        or type(model.provider) is not str
        or type(model.model_id) is not str
    ):
        raise TypeError("model must be a ModelRef of strings")
    return {"provider": model.provider, "modelId": model.model_id}


_COMPACTION_TOKENS = ("reserveTokens", "keepRecentTokens", "backgroundTokens")


def _compaction_fields(policy: object, path: str) -> dict[str, object]:
    """Pi ``compactionFields``: the set fields, or a refusal."""
    if not isinstance(policy, Mapping):
        raise TypeError(f"{path} must be a mapping of compaction settings")
    unknown = set(policy) - {"enabled", *_COMPACTION_TOKENS}
    if unknown:
        raise ValueError(f"{path} has unknown fields: {sorted(map(str, unknown))}")
    fields: dict[str, object] = {}
    enabled = policy.get("enabled")
    if enabled is not None:
        if type(enabled) is not bool:
            raise TypeError(f"{path}.enabled must be a bool")
        fields["enabled"] = enabled
    for key in _COMPACTION_TOKENS:
        value = policy.get(key)
        if value is None:
            continue
        if type(value) is not int or not 0 <= value <= 2**53 - 1:
            raise ValueError(
                f"compaction.{key} must be an integer 0 or more, got {value!r}"
            )
        fields[key] = value
    return fields


def _compaction(settings: object) -> object:
    """Pi ``compactionSettings``: a stored copy without unset fields."""
    if settings is UNSET or settings is None:
        return settings
    if not isinstance(settings, Mapping):
        raise TypeError("compaction must be a mapping of compaction settings")
    policy = {key: value for key, value in settings.items() if key != "modelOverrides"}
    fields = _compaction_fields(policy, "compaction")
    overrides = settings.get("modelOverrides")
    if overrides is None:
        return fields
    if not isinstance(overrides, Mapping) or any(type(k) is not str for k in overrides):
        raise TypeError("compaction.modelOverrides must be a mapping by model name")
    fields["modelOverrides"] = {
        key: _compaction_fields(override, f"compaction.modelOverrides[{key!r}]")
        for key, override in overrides.items()
    }
    return fields


def _scalars(change: AgentChange) -> None:
    level = change.thinking_level
    if level is not UNSET and level is not None:
        if type(level) is not str or level not in THINKING_LEVELS:
            raise ValueError(f"thinking level must be one of {THINKING_LEVELS}")
    for text in (change.instructions, change.cwd):
        if text is not UNSET and text is not None and type(text) is not str:
            raise TypeError("instructions and cwd must be exact strings")
    turns = change.max_turns
    if (
        turns is not UNSET
        and turns is not None
        and (type(turns) is not int or not 1 <= turns <= 2**53 - 1)
    ):
        raise ValueError(f"maxTurns must be an integer 1 or more, got {turns!r}")


def _listed(value: object, allowed: tuple[str, ...]) -> object:
    return value if value is UNSET or value is None else _edit(value, allowed)


def validated_change(change: AgentChange) -> dict[str, object]:
    """The stored value per field (``UNSET`` keeps, ``None`` clears), fully
    validated before any document is touched."""

    if type(change) is not AgentChange:
        raise TypeError("configure takes an AgentChange")
    _scalars(change)
    return {
        "model": _model(change.model),
        "thinkingLevel": change.thinking_level,
        "extensions": _listed(change.extensions, ("add", "remove")),
        "tools": _listed(change.tools, ("remove",)),
        "modelTools": _listed(change.model_tools, ("remove", "add")),
        "instructions": change.instructions,
        "cwd": change.cwd,
        "maxTurns": change.max_turns,
        "compaction": _compaction(change.compaction),
    }


def _write(state: Any, values: Mapping[str, object]) -> None:
    for key, value in values.items():
        if value is None:
            state.pop(key, None)
        elif value is not UNSET:
            state[key] = value


def configure(tx: SyncTx, conversation_id: int, change: AgentChange) -> None:
    """Apply one change in a ``Session.commit`` (Pi ``configure``).

    The change is validated before the document is opened, so a refused
    change neither writes nor creates ``pi.agent``.
    """
    values = validated_change(change)
    _write(tx.doc(AGENT_DOC, conversation_id=conversation_id), values)


async def aconfigure(tx: AsyncTx, conversation_id: int, change: AgentChange) -> None:
    """:func:`configure` in a ``Session.acommit``."""
    values = validated_change(change)
    _write(await tx.doc(AGENT_DOC, conversation_id=conversation_id), values)


def _append_missing(target: MutableSequence[str], names: Sequence[str]) -> None:
    for name in names:
        if identity(name) not in _keys(target):
            target.append(name)


def add_tool_names(state: Any, added: Sequence[str]) -> None:
    """Pi ``addTools`` on a ``pi.agent`` draft (sync or awaited async).

    A ``tools`` list gets each name it lacks appended and ``{remove}`` loses
    the names; an unset ``tools`` already enables every tool. A ``modelTools``
    list gets the names appended; an unset or edit ``modelTools`` gets them
    appended to its ``add`` (loading deferred tools) and dropped from its
    ``remove``. By name (UTF-16 identity), without the registry.
    """

    if not isinstance(added, Sequence) or isinstance(added, str):
        raise TypeError("add_tools takes an ordered sequence of names")
    names = [_name(item) for item in added]
    keys = _keys(names)
    tools = state.get("tools")
    if isinstance(tools, MutableSequence):
        _append_missing(tools, names)
    elif tools is not None and _keys(tools["remove"]) & keys:
        state["tools"] = {
            "remove": [n for n in tools["remove"] if identity(n) not in keys]
        }
    model_tools = state.get("modelTools")
    if isinstance(model_tools, MutableSequence):
        _append_missing(model_tools, names)
        return
    current: Mapping[str, Any] = {} if model_tools is None else model_tools
    remove = [n for n in current.get("remove", []) if identity(n) not in keys]
    add = list(current.get("add", []))
    _append_missing(add, names)
    # Assigned whole; a document write of an equal value records no change.
    state["modelTools"] = {**({"remove": remove} if remove else {}), "add": add}


def copy_owner_agent(tx: SyncTx, conversation_id: int, owner: int | None) -> None:
    """Pi ``createAgent`` for a new conversation in a ``Session.commit``: a
    task-owned one copies its owner task's conversation agent, an ownerless
    one starts empty. Forks keep their ``asOf`` copy through the document's
    fork policy."""

    if owner is None:
        return
    stored = tx.doc(AGENT_DOC, conversation_id=owner).snapshot().thaw()
    tx.doc(AGENT_DOC, conversation_id=conversation_id).update(stored)


@dataclass(frozen=True, slots=True)
class Agent(Generic[ToolT]):
    """A resolved agent (Pi ``Agent``)."""

    model: ModelRef | None
    thinking_level: str
    extensions: tuple[Extension[ToolT], ...]
    tools: tuple[ToolT, ...]
    callable: tuple[ToolT, ...]
    deferred: tuple[ToolT, ...]
    sections: tuple[PromptSection, ...]
    instructions: str | None = None
    cwd: str | None = None
    max_turns: int | None = None
    # This conversation's compaction settings over the harness's.
    compaction: Mapping[str, Any] | None = None


def _is(left: str, right: str) -> bool:
    return identity(left) == identity(right)


def agent_hooks(agent: Agent[Any], task_name: str) -> list[tuple[str, object]]:
    """Handlers of the selected extensions' hooks for a task, in order."""
    return extension_hooks(agent.extensions, task_name)


def extension_hooks(
    extensions: Iterable[Extension[Any]], task_name: str
) -> list[tuple[str, object]]:
    """Handlers of ``extensions``' hooks for a task, in order."""
    return [
        (extension.name, hook.handlers)
        for extension in extensions
        for hook in extension.hooks
        if _is(hook.task, task_name)
    ]


def section_extension(agent: Agent[Any], key: str) -> str | None:
    """The last selected extension that provides or wraps section ``key``."""
    found = None
    for extension in agent.extensions:
        if any(_is(section.key, key) for section in extension.sections) or any(
            type(wrap) is WrapSection and _is(wrap.section, key)
            for wrap in extension.wraps
        ):
            found = extension.name
    return found


def tool_extension(agent: Agent[Any], name: str) -> str | None:
    """The last selected extension that provides or wraps tool ``name``."""
    found = None
    for extension in agent.extensions:
        if any(_is(tool.name, name) for tool in extension.tools) or any(
            type(wrap) is WrapTool and _is(wrap.tool, name) for wrap in extension.wraps
        ):
            found = extension.name
    return found


def _unique(names: Iterable[str]) -> list[str]:
    """Names in order, a repeated one (by UTF-16 identity) at its first place."""
    seen: set[bytes] = set()
    kept = []
    for name in names:
        key = identity(name)
        if key not in seen:
            seen.add(key)
            kept.append(name)
    return kept


def select_extensions(
    stored: object, snapshot: RegistrySnapshot[ToolT], settings: Settings
) -> tuple[Extension[ToolT], ...]:
    """The installed extensions ``pi.agent``'s stored selection names (Pi
    ``selectExtensions``)."""
    if _is_list(stored):
        selected = list(cast(Sequence[str], stored))
    else:
        base = (
            [_name(e) for e in settings.extensions]
            if settings.extensions is not None
            else [e.name for e in snapshot.installed()]
        )
        edit = cast(Mapping[str, list[str]], stored or {})
        removed = _keys(edit.get("remove", []))
        selected = [
            n for n in (*base, *edit.get("add", [])) if identity(n) not in removed
        ]
    found = (snapshot.extension(name) for name in _unique(selected))
    return tuple(extension for extension in found if extension is not None)


Routed = tuple[ToolT, Routing]


def _is_list(stored: object) -> bool:
    """A stored array: a list, a tuple or a document draft list."""
    return isinstance(stored, Sequence) and not isinstance(stored, str | Mapping)


def _filter(tools: Sequence[Routed[ToolT]], stored: object) -> list[Routed[ToolT]]:
    if stored is None:
        return list(tools)
    if _is_list(stored):
        by_key = {identity(route.name): (tool, route) for tool, route in tools}
        wanted = cast(Sequence[str], stored)
        return [by_key[identity(n)] for n in _unique(wanted) if identity(n) in by_key]
    removed = _keys(cast(Mapping[str, Sequence[str]], stored)["remove"])
    return [item for item in tools if identity(item[1].name) not in removed]


def _offered(tools: Sequence[Routed[ToolT]], stored: object) -> list[Routed[ToolT]]:
    if _is_list(stored):
        return _filter(tools, stored)
    edit = cast(Mapping[str, Sequence[str]], stored or {})
    removed = _keys(edit.get("remove", []))
    kept = [
        item
        for item in tools
        if not item[1].deferred and identity(item[1].name) not in removed
    ]
    by_key = {identity(route.name): (tool, route) for tool, route in tools}
    loaded = []
    for name in _unique(edit.get("add", [])):
        found = by_key.get(identity(name))
        if found is not None and found[1].deferred and identity(name) not in removed:
            loaded.append(found)
    return [*kept, *loaded]


def _wrap(
    items: dict[bytes, Any],
    target: str,
    wrap: Callable[[Any], Any],
    name_of: Callable[[Any], str],
    report: Callable[[BaseException], None],
) -> None:
    key = identity(target)
    item = items.get(key)
    if item is None:
        return
    try:
        wrapped = wrap(item)
        if identity(name_of(wrapped)) != key:
            raise ValueError(f"Wrapper renamed {target} to {name_of(wrapped)}")
        items[key] = wrapped
    except Exception as error:  # noqa: BLE001 - a wrapper's failure is reported, as in Pi
        del items[key]
        report(error)


def _wrap_tool(inner: Callable[[ToolT], ToolT]) -> Callable[[Routed[ToolT]], Any]:
    def wrapped(item: Routed[ToolT]) -> Routed[ToolT]:
        tool = inner(item[0])
        return tool, check_tool(tool)

    return wrapped


def _compose(
    extensions: Sequence[Extension[ToolT]],
    snapshot: RegistrySnapshot[ToolT],
    report: Callable[[BaseException, str], None],
) -> tuple[list[Routed[ToolT]], list[PromptSection]]:
    """Same names replace in place in extension order; then every wrapper of
    the selected extensions wraps its current target, in order. A wrapped
    tool must again be a valid registration; its routing is read once."""

    composed: dict[bytes, Routed[ToolT]] = {}
    sections: dict[bytes, PromptSection] = {}
    for extension in extensions:
        for tool in extension.tools:
            route = snapshot.routing(tool)
            composed[identity(route.name)] = (tool, route)
        for section in extension.sections:
            sections[identity(section.key)] = section

    for extension in extensions:
        for wrap in extension.wraps:

            def failed(error: BaseException, name: str = extension.name) -> None:
                report(error, name)

            if type(wrap) is WrapTool:
                _wrap(
                    composed,
                    wrap.tool,
                    _wrap_tool(wrap.wrap),
                    lambda r: r[1].name,
                    failed,
                )
            elif type(wrap) is WrapSection:
                _wrap(sections, wrap.section, wrap.wrap, lambda s: s.key, failed)
    return list(composed.values()), list(sections.values())


def resolve_agent(
    state: Mapping[str, Any] | None,
    snapshot: RegistrySnapshot[ToolT],
    settings: Settings,
    report: Callable[[BaseException, str], None],
) -> Agent[ToolT]:
    """Resolve stored ``state`` (absent: every field unset) against
    ``snapshot`` and ``settings``; ``report`` gets each wrapper failure with
    its extension's name."""

    stored = state or {}
    extensions = select_extensions(stored.get("extensions"), snapshot, settings)
    composed, sections = _compose(extensions, snapshot, report)

    def by(caller: Caller) -> Callable[[Routed[ToolT]], bool]:
        return lambda item: item[1].callers is None or caller in item[1].callers

    enabled = _filter(composed, stored.get("tools"))
    model_callable = [item for item in enabled if by("model")(item)]
    offered = _offered(model_callable, stored.get("modelTools"))
    # By identity, as Pi's Set of registrations: never a tool's own equality.
    shown = {id(tool) for tool, _ in offered}
    deferred = [
        tool
        for tool, route in model_callable
        if route.deferred and id(tool) not in shown
    ]
    instructions = stored.get("instructions")
    agent_sections = list(sections)
    if instructions is not None:
        text = cast(str, instructions)

        async def render(_prompt: object) -> str:
            return text

        agent_sections.append(PromptSection(INSTRUCTIONS_KEY, render))
    model = stored.get("model")
    return Agent(
        model=None if model is None else ModelRef(model["provider"], model["modelId"]),
        thinking_level=stored.get("thinkingLevel", "off"),
        extensions=extensions,
        tools=tuple(tool for tool, _ in offered),
        callable=tuple(item[0] for item in enabled if by("tools")(item)),
        deferred=tuple(deferred),
        sections=tuple(agent_sections),
        instructions=instructions,
        cwd=stored.get("cwd"),
        max_turns=stored.get("maxTurns"),
        compaction=stored.get("compaction"),
    )
