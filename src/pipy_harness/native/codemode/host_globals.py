"""Declared host globals of a codemode script (DE38a1).

Pi pi-codemode (pin ``f9a26365``) ``src/runtime/execution.ts``
(``checkGlobals``, ``RESERVED_GLOBALS``) and ``src/runtime/prelude-source.ts``
(``caller``); Pi durable ``src/codemode/codemode.ts`` (``CodemodeGlobal``):

- A **declaration** is a name and an argument convention, ``spread``. A
  name is a function (``next``) or one namespace plus member
  (``lookup.first``): ASCII identifiers that are not Python keywords and
  do not start with ``_``. A function or namespace name may not be a
  binding the prelude makes (:data:`RESERVED_GLOBALS`, the built-in
  ``models`` namespace included). Duplicates and a function that is also a
  namespace are refused (:func:`check_globals`). Only the durable tool
  declares the ``models`` members (:data:`MODEL_GLOBALS`): the catalog
  reads of :data:`CATALOG_GLOBALS` (DE38a2, ``durable/codemode_models.py``)
  and the paid calls of :data:`MODEL_CALL_GLOBALS`, which it routes to
  hidden tools (DE38b5, ``durable/codemode_model_tools.py``). A Python built-in such as
  ``next`` may be declared: it shadows the built-in in the script's
  namespace only, as the script's own assignment would (Pi's counter
  global is ``next``).
- The guest sends a call's arguments as its **positional list**: a spread
  global every argument, any other its first one, so an omitted argument
  is ``[]`` and ``None`` is ``[None]``. The executor gets the list of a
  spread global, else the first argument or :data:`NO_ARGUMENT`
  (:func:`executor_arguments`).
- An **executor** is a blocking host function ``execute(args, call)``
  that returns a JSON value (``None`` included). ``call.cancel`` is set
  once the script's call has nowhere to go (the script ended, the call
  was stopped or diverged); an executor that waits returns or raises then.
  A durable codemode call journals the answer before the script sees it,
  but an executor killed before that commit runs again, so it is a read
  or an idempotent host action; irreversible work is a tool (DE38
  decision 1).

The durable tool pins the declarations in its start, never the executors
(``durable/codemode_journal.py``). See
``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38a1).
"""

from __future__ import annotations

import keyword
import re
import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Final

from pipy_harness.native.codemode.prelude import GUEST_BINDINGS

# What a name's parts may be: ASCII identifiers, not private.
_PART = re.compile(r"[A-Za-z][A-Za-z0-9_]*\Z")

# Function and namespace names a declaration may not take: the prelude's
# bindings, ``api`` and the ``models`` namespace DE38a2 adds.
RESERVED_GLOBALS: Final[frozenset[str]] = frozenset(GUEST_BINDINGS) | {"api", "models"}
# What the durable tool declares itself to answer ``api(...)`` (Pi 1.9).
API_GLOBAL: Final = "api"
# The catalog reads of ``models`` (Pi ``CATALOG_GLOBALS`` in Python
# spelling, DE38 decision 5), in Pi's order.
CATALOG_GLOBALS: Final[tuple[str, ...]] = (
    "models.get_models_of_type",
    "models.get_available_of_type",
    "models.get_model_of_type",
)
# The two paid calls of ``models`` (Pi ``Object.keys(MODEL_CALLS)``): the
# durable tool turns each call into a call of a hidden tool (DE38b5).
MODEL_CALL_GLOBALS: Final[tuple[str, ...]] = (
    "models.classify",
    "models.generate_images",
)
# Every member of ``models`` the durable tool itself declares, in Pi's
# order: the reads, then the paid calls.
MODEL_GLOBALS: Final[tuple[str, ...]] = CATALOG_GLOBALS + MODEL_CALL_GLOBALS


class _NoArgument:
    """The type of :data:`NO_ARGUMENT`."""

    _instance: _NoArgument | None = None

    def __new__(cls) -> _NoArgument:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "NO_ARGUMENT"

    def __bool__(self) -> bool:
        return False

    def __reduce__(self) -> str:
        return "NO_ARGUMENT"


# What a non-spread global's executor gets when the script passed nothing.
NO_ARGUMENT: Final[Any] = _NoArgument()


@dataclass(frozen=True, slots=True)
class DeclaredGlobal:
    """A global as a run declares it (Pi ``{name, spread}``)."""

    name: str
    spread: bool = False


@dataclass(frozen=True, slots=True)
class GlobalCall:
    """What an executor gets besides the arguments: ``cancel`` is set once
    the call's answer has nowhere to go."""

    cancel: threading.Event


Executor = Callable[[Any, GlobalCall], Any]


@dataclass(frozen=True, slots=True)
class CodemodeGlobal:
    """A host function scripts call as a global (Pi ``CodemodeGlobal``)."""

    name: str
    execute: Executor
    spread: bool = False

    @property
    def declaration(self) -> DeclaredGlobal:
        return DeclaredGlobal(self.name, self.spread)


def _valid_part(part: str, *, top: bool) -> bool:
    if not _PART.match(part) or keyword.iskeyword(part):
        return False
    return not top or part not in RESERVED_GLOBALS


def check_globals(
    declarations: Iterable[DeclaredGlobal], *, builtin: bool = False
) -> None:
    """Refuse an invalid set of declarations with ``ValueError`` (Pi
    ``checkGlobals``). ``builtin`` admits the tool's own
    :data:`MODEL_GLOBALS` and ``api``: a run's pinned declarations hold them, a host's
    ``globals`` never do."""

    names: set[str] = set()
    functions: set[str] = set()
    namespaces: set[str] = set()
    for declared in declarations:
        name = declared.name
        if type(declared.spread) is not bool:
            raise ValueError(f'Global "{name}": spread must be a bool')
        parts = name.split(".") if type(name) is str else []
        own = builtin and (name == API_GLOBAL or name in MODEL_GLOBALS)
        if not 1 <= len(parts) <= 2 or not all(
            _valid_part(part, top=index == 0 and not own)
            for index, part in enumerate(parts)
        ):
            raise ValueError(f'Invalid global name "{name}"')
        if name in names:
            raise ValueError(f'Global "{name}" is already registered')
        names.add(name)
        (namespaces if len(parts) == 2 else functions).add(parts[0])
    for name in sorted(functions & namespaces):
        raise ValueError(f'Global "{name}" conflicts with the namespace "{name}"')


def executor_arguments(args: Sequence[Any], *, spread: bool) -> Any:
    """What an executor gets for a call's positional list."""

    if spread:
        return list(args)
    return args[0] if args else NO_ARGUMENT


__all__ = [
    "API_GLOBAL",
    "CATALOG_GLOBALS",
    "MODEL_CALL_GLOBALS",
    "MODEL_GLOBALS",
    "NO_ARGUMENT",
    "RESERVED_GLOBALS",
    "CodemodeGlobal",
    "DeclaredGlobal",
    "Executor",
    "GlobalCall",
    "check_globals",
    "executor_arguments",
]
