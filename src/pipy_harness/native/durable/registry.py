"""Durable extension registry (DE21b, Pi 1.5.0 ``harness/registry.ts``).

An application-owned registry holds installed extensions in order. Installing
an extension whose name is installed replaces it at its position; otherwise
it is appended. Uninstalling matches the name, whichever object is passed.
Each change builds and validates the next immutable snapshot and then
publishes it; an invalid change publishes nothing. Old snapshots stay as they
were, so a reader keeps the snapshot it took for as long as it needs it.

The built-in task names (``pi.generation``, ``pi.tool``, ``pi.compaction``)
are reserved: an extension task may not take them, nor a name another
extension's task holds. Tool names and section keys are unique within one
extension, section keys match ``[a-z][a-z0-9_-]*`` and ``instructions`` is
reserved for the agent's instructions. Names compare by UTF-16 identity, as
Pi compares JavaScript strings. Tool registrations are immutable values
(:func:`check_tool`), so a snapshot keeps what it offers. A scheduler
built with an agent source runs the registry's extension tasks (DE23).
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Generic, Literal, Protocol, TypeVar

from .prompt import PromptSection
from .task_values import identity
from .tasks import Task, capture

INSTRUCTIONS_KEY = "instructions"
SECTION_KEY = re.compile(r"[a-z][a-z0-9_-]*\Z")
BUILTIN_TASK_NAMES = ("pi.generation", "pi.tool", "pi.compaction")
Caller = Literal["model", "tools"]


class RegisteredTool(Protocol):
    """What resolution reads of a tool (Pi ``ToolRegistration``)."""

    @property
    def name(self) -> str: ...

    @property
    def callers(self) -> tuple[Caller, ...] | None: ...

    @property
    def deferred(self) -> bool: ...


ToolT = TypeVar("ToolT", bound=RegisteredTool)


@dataclass(frozen=True, slots=True)
class WrapTool(Generic[ToolT]):
    """Wrap the selected tool named ``tool`` (Pi ``wrapTool``)."""

    tool: str
    wrap: Callable[[ToolT], ToolT]


@dataclass(frozen=True, slots=True)
class WrapSection:
    """Wrap the selected section keyed ``section`` (Pi ``wrapSection``)."""

    section: str
    wrap: Callable[[PromptSection], PromptSection]


@dataclass(frozen=True, slots=True)
class Hook:
    """Handlers for one task's hooks (Pi ``hook``); composed by DE22.

    ``handlers`` maps exact hook names to callables. A ``dict`` is copied
    into a read-only mapping here, so a later change to the caller's dict
    cannot change a published snapshot or a phase that selected it.
    """

    task: str
    handlers: object

    def __post_init__(self) -> None:
        if type(self.handlers) in (dict, MappingProxyType):
            owned = MappingProxyType(dict(self.handlers))  # type: ignore[call-overload]
            object.__setattr__(self, "handlers", owned)


@dataclass(frozen=True, slots=True, eq=False)
class Extension(Generic[ToolT]):
    """A named bundle of tools, sections, wrappers, tasks and hooks."""

    name: str
    tools: tuple[ToolT, ...] = ()
    sections: tuple[PromptSection, ...] = ()
    wraps: tuple[WrapTool[ToolT] | WrapSection, ...] = ()
    tasks: tuple[Task[Any, Any, Any], ...] = ()
    hooks: tuple[Hook, ...] = field(default=())
    # Namespaces whose tools may still arrive (Pi ``ToolNamespace.pending``):
    # scripts call ``<name>__<tool>`` before it is there (``pending_tools``).
    pending_namespaces: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Routing:
    """A tool's routing values, read once when it is installed or wrapped."""

    name: str
    callers: tuple[Caller, ...] | None
    deferred: bool


_ABSENT = object()


def check_tool(tool: object) -> Routing:
    """Validate a tool registration and capture its routing values.

    A registration is a frozen dataclass with ``name`` (exact string),
    ``callers`` (``None`` or a tuple of the exact strings ``model`` and
    ``tools``) and ``deferred`` (bool). Resolution uses the captured values,
    so a snapshot keeps offering what it offered even if a registration's
    attributes are computed or change later.
    """

    params = getattr(type(tool), "__dataclass_params__", None)
    name, callers, deferred = (
        getattr(tool, part, _ABSENT) for part in ("name", "callers", "deferred")
    )
    if (
        params is None
        or not params.frozen
        or type(name) is not str
        or type(deferred) is not bool
        or callers is not None
        and (
            type(callers) is not tuple
            or any(type(c) is not str or c not in ("model", "tools") for c in callers)
        )
    ):
        raise TypeError(
            "A tool registration is a frozen dataclass with name (str), "
            "callers (None or a tuple of model/tools) and deferred (bool)"
        )
    owned = None if callers is None else tuple(str(c) for c in callers)
    return Routing(str(name), owned, bool(deferred))  # type: ignore[arg-type]


def _parts(extension: Extension[Any]) -> None:
    """Tuples only, so a published snapshot cannot change through a list the
    caller still holds; exact string wrapper targets and hook task names."""

    for part in ("tools", "sections", "wraps", "tasks", "hooks"):
        if type(getattr(extension, part)) is not tuple:
            raise TypeError(f"Extension {part} must be a tuple")
    names = extension.pending_namespaces
    if type(names) is not tuple or any(type(n) is not str or not n for n in names):
        raise TypeError("Extension pending_namespaces are a tuple of names")
    for wrap in extension.wraps:
        target = (
            wrap.tool
            if type(wrap) is WrapTool
            else wrap.section
            if type(wrap) is WrapSection
            else None
        )
        if type(target) is not str or not callable(wrap.wrap):
            raise TypeError("A wrapper is a WrapTool or WrapSection of an exact name")
    for hook in extension.hooks:
        if type(hook) is not Hook or type(hook.task) is not str:
            raise TypeError("A hook is a Hook of an exact task name")
    for task in extension.tasks:
        if type(task) is not Task:
            raise TypeError("An extension task is a Task definition")


def validate_extension(extension: Extension[Any]) -> None:
    """Immutable tool registrations and unique, valid, unreserved section
    keys; tool names are unique on the published routing (UTF-16 identity)."""

    if type(extension) is not Extension or type(extension.name) is not str:
        raise TypeError("Install an Extension with an exact string name")
    _parts(extension)
    for tool in extension.tools:
        check_tool(tool)
    # Tool names are checked once, on the routing the snapshot publishes
    # (``_capture_routes``), where a retained registration keeps its name.
    sections: set[str] = set()
    for section in extension.sections:
        key = section.key
        if type(key) is not str or key == "":
            raise TypeError(f"Extension {extension.name} has a section without a key")
        # The key of a tagged section is its text's tag; an untagged
        # section's key only names it (Pi 1.9).
        if section.tag is not False and SECTION_KEY.match(key) is None:
            raise TypeError(
                f"Tagged section key {key!r} must match {SECTION_KEY.pattern}"
            )
        if key == INSTRUCTIONS_KEY:
            raise ValueError(
                f"Section key {key} is reserved for the agent's instructions"
            )
        if key in sections:
            raise ValueError(
                f"Extension {extension.name} has two sections with key {key}"
            )
        sections.add(key)


def _capture_routes(
    extensions: tuple[Extension[ToolT], ...],
    previous: RegistrySnapshot[ToolT] | None,
) -> dict[int, Routing]:
    """The routing values a snapshot publishes, keyed by registration id.

    The snapshot holds every tool, so their ids stay unique while it lives.
    Names are checked again on the captured values, as a computed name may
    differ from the one validation read. An extension object ``previous``
    published keeps the routing it captured, so a change elsewhere never
    re-reads (or refuses) a retained extension; those routes are taken
    first, so a new extension sharing one of its registrations routes it the
    same way.
    """

    routes: dict[int, Routing] = {}
    if previous is not None:
        for extension in extensions:
            if any(e is extension for e in previous._extensions):
                for tool in extension.tools:
                    routes[id(tool)] = previous._routes[id(tool)]
    for extension in extensions:
        seen: set[bytes] = set()
        for tool in extension.tools:
            # A registration listed twice is captured once.
            routing = routes.get(id(tool)) or check_tool(tool)
            routes[id(tool)] = routing
            if identity(routing.name) in seen:
                raise ValueError(
                    f"Extension {extension.name} has two tools named {routing.name}"
                )
            seen.add(identity(routing.name))
    return routes


@dataclass(frozen=True, slots=True)
class _TaskEntry:
    name: str
    task: Task[Any, Any, Any] | None
    declaration: Task[Any, Any, Any] | None
    extension: str | None


class RegistrySnapshot(Generic[ToolT]):
    """Immutable published registry state (Pi ``RegistrySnapshot``)."""

    __slots__ = ("_by_name", "_captured", "_extensions", "_routes", "_tasks")
    _extensions: tuple[Extension[ToolT], ...]
    _routes: Mapping[int, Routing]
    _captured: Mapping[int, Task[Any, Any, Any]]

    def __init__(
        self,
        extensions: Sequence[Extension[ToolT]],
        previous: RegistrySnapshot[ToolT] | None = None,
        fresh: Mapping[int, Task[Any, Any, Any]] | None = None,
    ) -> None:
        tasks: dict[bytes, _TaskEntry] = {
            identity(name): _TaskEntry(name, None, None, None)
            for name in BUILTIN_TASK_NAMES
        }
        # A task's declaration is captured once, before the snapshot that
        # first publishes it is built (``fresh``, outside the registry lock);
        # later snapshots carry that capture forward, so reflection on a
        # published Task changes nothing a scheduler runs.
        carried = {} if previous is None else previous._captured
        captured: dict[int, Task[Any, Any, Any]] = {}
        for extension in extensions:
            for task in extension.tasks:
                declaration = (
                    captured.get(id(task))
                    or carried.get(id(task))
                    or (fresh or {}).get(id(task))
                )
                if declaration is None:
                    declaration = capture(task)
                captured[id(task)] = declaration
                key = identity(declaration.name)
                if key in tasks:
                    raise ValueError(
                        f"Task {declaration.name} of extension {extension.name} "
                        "is already installed"
                    )
                tasks[key] = _TaskEntry(
                    declaration.name, task, declaration, extension.name
                )
        self._captured = MappingProxyType(captured)
        self._extensions = tuple(extensions)
        self._by_name = MappingProxyType(
            {identity(e.name): e for e in self._extensions}
        )
        self._tasks = MappingProxyType(tasks)
        self._routes = MappingProxyType(_capture_routes(self._extensions, previous))

    def routing(self, tool: ToolT) -> Routing:
        """The routing values captured when ``tool`` was installed."""
        return self._routes[id(tool)]

    def installed(self) -> tuple[Extension[ToolT], ...]:
        return self._extensions

    def extension(self, name: str) -> Extension[ToolT] | None:
        return self._by_name.get(identity(name))

    def tools(self) -> tuple[tuple[Extension[ToolT], ToolT], ...]:
        return tuple((e, tool) for e in self._extensions for tool in e.tools)

    def sections(self) -> tuple[tuple[Extension[ToolT], PromptSection], ...]:
        return tuple((e, item) for e in self._extensions for item in e.sections)

    def task_names(self) -> tuple[str, ...]:
        """Built-in names first, then extension tasks in install order."""
        return tuple(entry.name for entry in self._tasks.values())

    def task(self, name: str) -> Task[Any, Any, Any] | None:
        """An extension's task definition; built-in names hold no definition."""
        found = self._tasks.get(identity(name))
        return None if found is None else found.task

    def extension_tasks(
        self,
    ) -> tuple[tuple[Task[Any, Any, Any], Task[Any, Any, Any], str], ...]:
        """Each extension task in install order: the installed Task, a copy
        of the declaration captured when it was first published (its name is
        the published name) and its extension's name."""
        return tuple(
            (entry.task, capture(entry.declaration), entry.extension)
            for entry in self._tasks.values()
            if entry.task is not None
            and entry.declaration is not None
            and entry.extension is not None
        )


class Registry(Generic[ToolT]):
    """Application-owned registry; snapshots are read without a lock."""

    def __init__(self) -> None:
        self._current: RegistrySnapshot[ToolT] = RegistrySnapshot(())
        self._listeners: list[Callable[[], None]] = []
        self._lock = threading.RLock()

    def snapshot(self) -> RegistrySnapshot[ToolT]:
        return self._current

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call ``listener`` after each publication; returns the unsubscribe.

        One registration per callback object, as Pi's listener set: a second
        subscription of the same object adds nothing, and its unsubscribe
        removes it.
        """
        with self._lock:
            if all(each is not listener for each in self._listeners):
                self._listeners.append(listener)

        def unsubscribe() -> None:
            with self._lock:
                self._listeners[:] = [
                    each for each in self._listeners if each is not listener
                ]

        return unsubscribe

    def install(self, extension: Extension[ToolT]) -> None:
        validate_extension(extension)
        key = identity(extension.name)

        def following(
            current: tuple[Extension[ToolT], ...],
        ) -> tuple[Extension[ToolT], ...]:
            keys = [identity(installed.name) for installed in current]
            if key in keys:
                at = keys.index(key)
                return (*current[:at], extension, *current[at + 1 :])
            return (*current, extension)

        _notify(self._publish(following, extension.tasks))

    def uninstall(self, extension: Extension[ToolT] | str) -> None:
        name = extension if type(extension) is str else extension.name  # type: ignore[union-attr]
        if type(name) is not str:
            raise TypeError("Uninstall an Extension or an exact string name")
        key = identity(name)

        def following(
            current: tuple[Extension[ToolT], ...],
        ) -> tuple[Extension[ToolT], ...] | None:
            if all(identity(installed.name) != key for installed in current):
                return None
            return tuple(e for e in current if identity(e.name) != key)

        _notify(self._publish(following))

    def _publish(
        self,
        following: Callable[
            [tuple[Extension[ToolT], ...]], tuple[Extension[ToolT], ...] | None
        ],
        tasks: tuple[Task[Any, Any, Any], ...] = (),
    ) -> tuple[Callable[[], None], ...]:
        """Build the next snapshot outside the lock, since building it reads
        host values (tool routing, task declarations) that may run host
        code, even code that changes this registry; publish it only if the
        registry did not change meanwhile, else build again on the newer
        state, so a nested change is never overwritten. An invalid change
        raises before anything is published."""
        # Captured at most once per change, across attempts; a declaration
        # a newer snapshot published meanwhile is taken from it instead.
        fresh: dict[int, Task[Any, Any, Any]] = {}
        for _attempt in range(_PUBLISH_ATTEMPTS):
            base = self._current
            extensions = following(base.installed())
            if extensions is None:
                return ()
            for task in tasks:
                if id(task) not in base._captured and id(task) not in fresh:
                    fresh[id(task)] = capture(task)
            try:
                snapshot = RegistrySnapshot(extensions, base, fresh)
            except Exception:
                # Refused against a base that changed while it was built:
                # judge the change again on the current state.
                if self._current is not base:
                    continue
                raise
            with self._lock:
                if self._current is base:
                    self._current = snapshot
                    return tuple(self._listeners)
        raise RuntimeError("The registry changed while every publication attempt ran")


_PUBLISH_ATTEMPTS = 100


def _notify(listeners: tuple[Callable[[], None], ...]) -> None:
    """Call every listener outside the registry lock (so one may
    unsubscribe or close what subscribed), each even when an earlier one
    raises; the first error is raised after all ran."""
    failure: BaseException | None = None
    for listener in listeners:
        try:
            listener()
        except BaseException as error:  # noqa: BLE001 - re-raised after the rest ran
            if failure is None:
                failure = error
    if failure is not None:
        raise failure
