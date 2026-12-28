"""Codemode guest prelude: runs inside CPython-on-WASI, never on the host.

The worker passes this file's source to the guest interpreter as
``python -I -S -B -c <source>``, so it runs as ``__main__`` there. Importing it
on the host only defines the helpers (tests use them directly); nothing reads
or writes a stream until :func:`main` runs.

Wire protocol (JSON, one object per line; spike result §4.1). The guest's
stdin and stdout carry it:

- host -> guest, first line: ``{"type": "run", "code": str, "tools": [{"name":
  str, "id": str, "description": str}], "store": {str: str}, "globals":
  [{"name": str, "spread": bool}]}``: the callable tools in order, each with
  its own name, the identifier scripts write and its ``ALL_TOOLS``
  description; what ``load()`` reads, each key's value as JSON text
  (``store`` may be left out: an empty store); and the host's declared
  globals (DE38a1), a function ``name`` or a namespace member ``ns.name``
  (``globals`` may be left out: none). ``"pending": [str]`` (may be left
  out) names namespaces whose tools may still arrive
- guest -> host: ``{"type": "call", "id": int, "name": str, "args": object}``;
  ids count up from 1. The guest may send further messages before the
  reply, with at most :data:`MAX_PENDING_REQUESTS` requests whose reply it
  has not read. A call line may be up to :data:`MAX_CALL_LINE_BYTES` long,
  every other line but an image or done line up to :data:`MAX_LINE_BYTES`
- host -> guest: ``{"type": "result", "id": int, "ok": true, "text": str}``
  (the call returns the tool's text), ``{"type": "result", "id": int, "ok":
  true, "value": <JSON>}`` (the call returns the tool's structured content) or
  ``{"type": "result", "id": int, "ok": false, "error": str}`` (the call
  raises ``ToolError``)
- guest -> host: ``{"type": "discover", "id": int, "name": str, "args":
  object}`` for ``search_tools``, ``describe_tool`` and ``describe_namespace``;
  ids continue the sequence of the tool calls. Replies come in the order
  the requests settle, not the order they were made
- host -> guest: ``{"type": "result", "id": int, "ok": true, "value": <JSON>}``
  (the helper returns the value) or ``{"type": "result", "id": int, "ok":
  false, "error": str}`` (the helper raises ``ValueError``)
- guest -> host: ``{"type": "global", "id": int, "name": str, "args":
  [<JSON>, ...]}`` for a declared global: its positional arguments, all of
  them for a ``spread`` global, else the first one (``[]`` when the script
  passed none); ids continue the same sequence and the reply is a
  discovery helper's (DE38a1)
- guest -> host: ``{"type": "text", "value": str}``, one per ``text()`` call,
  and ``{"type": "text", "value": str, "console": true}``, one per
  ``print()`` call or direct write to ``sys.stdout``/``sys.stderr`` (Pi's
  ``console.*``), in order and never buffered. A value longer than
  ``TEXT_PIECE_CHARS`` goes in pieces of that many characters, each but the
  last with ``"more": true``, sent one after another; the host joins them
  into one item
- guest -> host: ``{"type": "image", "data": str, "mimeType": str}``, one per
  ``image()`` call, in order with the text messages: base64 data of a PNG,
  JPEG, GIF or WebP image and the type its first bytes show
- guest -> host, last: ``{"type": "done", "ok": true}`` or ``{"type": "done",
  "ok": false, "error": {"type": str, "message": str, "traceback": str}}``. A
  successful script that changed the store adds ``"writes": [[key, json],
  [key], ...]``: a key's new value as JSON text, or the key alone for one it
  deleted. A ``done`` line with writes may be longer than other lines (the
  host allows for the store's limits)

Deterministic mode (DE35a): the worker passes the extra argument
``deterministic`` (removed from ``sys.argv`` before the script runs). Every
host message, the run request included, is then a frame,
``<byte length>\n<JSON>``, read without a buffer that depends on how the pipe
splits it. Each ``result`` carries ``"seq"``, its number in the order the
host delivers results (1, 2, ...); the prelude processes them in that order.
Before every blocking read of a result the guest sends ``{"type": "idle",
"seq": int, "issued": int}``: the last result it processed (0: none) and the
requests it has made so far, once per ``seq``. ``done`` adds ``"during":
{"seq": int, "issued": int}``. Discovery requests are the run's globals.

Lines are UTF-8 JSON in both directions; a guest line with a lone surrogate
uses JSON's ASCII escapes, which carry it.

The traceback keeps only frames from the script (``<codemode>``). A malformed
host message ends the guest with :data:`EXIT_PROTOCOL` before anything else
runs, so a broken channel can never be mistaken for a script outcome.

Everything here is a convenience for well-behaved scripts, not a security
boundary: the script runs in this same interpreter and can write any bytes to
fd 1. The host treats every guest message as untrusted.
"""

from __future__ import annotations

import builtins
import gc
import io
import json
import os
import sys

# Guest startup cost matters: keep typing out of the guest's imports.
TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from typing import IO, Any, NoReturn

SCRIPT_FILENAME = "<codemode>"
EXIT_PROTOCOL = 3
MAX_LISTED_TOOLS = 20
MAX_CLOSE_MATCHES = 5
DISCOVERY_NAMES = ("search_tools", "describe_tool", "describe_namespace")
# Every name the prelude binds for a script; a declared global may not take
# one (``host_globals.RESERVED_GLOBALS``).
GUEST_BINDINGS = (
    "tools",
    "ALL_TOOLS",
    "text",
    "image",
    "ToolError",
    "store",
    "load",
    *DISCOVERY_NAMES,
)
DEFAULT_SEARCH_LIMIT = 8
# Requests the guest may have made whose reply it has not read. The host
# counts a request until its reply is written in full and treats one more as
# a protocol violation; a script that submits more waits for a reply first.
MAX_PENDING_REQUESTS = 16

# Pi's limits of ``store()``: characters of one value's JSON, and of every
# key and value together. They count Python characters of the JSON text
# ``store_json`` writes (Pi: UTF-16 units of ``JSON.stringify``).
MAX_STORE_VALUE_CHARS = 256 * 1024
MAX_STORE_TOTAL_CHARS = 1024 * 1024
STORE_HINT = (
    "store() is for small state such as IDs or summaries. Show images with "
    "image(), keep large data in variables, or write it to a file with a tool."
)

# Pi's output cap for one script, here for the base64 data of its images
# alone: past it ``image()`` raises. The host caps text and images together
# (``ScriptLimits.output_chars``); a test pins that they match.
MAX_IMAGE_CHARS = 16 * 1024 * 1024
# The characters of one text message. A character takes at most 12 bytes of
# the line (an escaped astral character), so a piece stays well within the
# host's 1 MiB line limit.
TEXT_PIECE_CHARS = 64 * 1024
# The host's limits on a line (``ScriptLimits.line_bytes``) and on a tool
# call line (``ScriptLimits.reply_bytes``); a test pins that they match. A
# request over them raises in the script rather than ending it.
MAX_LINE_BYTES = 1024 * 1024
MAX_CALL_LINE_BYTES = 16 * 1024 * 1024
IMAGE_HELPER_EXPECTS = (
    "image expects a non-empty image URL string, an object with image_url, or "
    'an image block {"type": "image", "data", "mimeType"}'
)
_BASE64_ALPHABET = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
)

_builtin_print = builtins.print

# Marks an omitted positional argument, so an explicit None is still rejected.
NO_ARGS: Any = object()


class ToolError(Exception):
    """A tool call failed; the message is the tool's error text. A durable
    call's error may carry ``structured_output`` (Pi's
    ``error.structuredOutput``): the tool's structured value, or a
    schema-less tool's text; the attribute is absent otherwise."""


# A cached ``ToolError`` without ``structured_output``.
_NO_OUTPUT: Any = object()


def _comparable(name: str) -> str:
    return "".join(char for char in name.lower() if char.isascii() and char.isalnum())


def spelled(name: str, names: Iterable[str]) -> str | None:
    """The one of ``names`` equal to ``name`` but for case and punctuation, or
    ``None`` for none or several (Pi's prelude): models trained elsewhere
    write ``tools.Bash`` for ``tools.bash``."""

    wanted = _comparable(name)
    found = [each for each in names if wanted and _comparable(each) == wanted]
    return found[0] if len(found) == 1 else None


def unknown_tool_message(
    name: str, available: Iterable[str], *, has_api: bool = False
) -> str:
    """Return the error text for a tool that does not exist. ``has_api``:
    the script can ask ``api()``.

    ``available`` holds the identifiers of the callable tools, in ``ALL_TOOLS``
    order. Close matches are named as Pi's prelude names them: the tools whose
    name is the same but for case and punctuation, else the ones whose name
    contains the wanted one or is contained in it. Without either, the most
    similar name is offered, which catches a misspelling.
    """

    names = list(available)
    wanted = _comparable(name)
    close = [candidate for candidate in names if _comparable(candidate) == wanted]
    if not close and wanted:
        close = [
            candidate
            for candidate in names
            if (known := _comparable(candidate))
            and (wanted in known or known in wanted)
        ]
    if not close:
        import difflib

        close = difflib.get_close_matches(name, names, n=1)
    message = f"tools.{name} does not exist."
    if close:
        listed = ", ".join(f"tools.{c}" for c in close[:MAX_CLOSE_MATCHES])
        message += f" Did you mean {listed}?"
    elif not names:
        return f"{message} No tools are available."
    elif len(names) <= MAX_LISTED_TOOLS:
        message += f" Available: {', '.join(names)}."
    hint = (
        f'api("{name}") shows the APIs it may mean.'
        if has_api
        else "ALL_TOOLS lists every tool; search_tools(query) finds tools by topic."
    )
    return f'{message} {hint} Check for a tool with "{name}" in tools.'


def tool_table(
    records: Iterable[dict[str, Any]],
) -> tuple[dict[str, str], list[dict[str, str]]]:
    """Return the keys of ``tools`` and the ``ALL_TOOLS`` entries.

    Each run-request record ``{name, id, description}`` is reachable by its
    identifier and by its own name. The first tool wins when two names give
    the same identifier, or when a name is another tool's identifier (Pi's
    prelude). An entry is named by the key that reaches its tool: the
    identifier, or the tool's own name when an earlier tool has the
    identifier. A tool that neither key reaches has no entry.
    """

    keys: dict[str, str] = {}
    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    for record in records:
        name, identifier = record["name"], record["id"]
        if name in seen:
            continue
        seen.add(name)
        keys.setdefault(identifier, name)
        keys.setdefault(name, name)
        key = tool_key(keys, name, identifier)
        if key is not None:
            entries.append({"name": key, "description": record["description"]})
    return keys, entries


def tool_key(keys: dict[str, str], name: str, identifier: str) -> str | None:
    """The key that reaches the tool ``name``: its identifier when it has it,
    else its own name, else ``None`` (earlier tools hold both keys)."""

    if keys.get(identifier) == name:
        return identifier
    if keys.get(name) == name:
        return name
    return None


def call_arguments(name: str, args: object, kwargs: dict[str, Any]) -> dict[str, Any]:
    """Return the JSON object a ``tools.<name>(...)`` call sends."""

    if args is not NO_ARGS and kwargs:
        raise TypeError(
            f"tools.{name}() takes one dict of arguments or keyword arguments, not both"
        )
    if args is NO_ARGS:
        return dict(kwargs)
    if not isinstance(args, dict):
        raise TypeError(
            f"tools.{name}() takes a dict of arguments, not {type(args).__name__}"
        )
    return args


def is_interpreter_attribute(name: str) -> bool:
    """Whether ``tools.<name>`` is the interpreter's (``__len__``), not a tool.

    A tool with such a name is reached as ``tools["<name>"]`` only.
    """

    return name.startswith("__") and name.endswith("__")


def _bound_tool(
    key: str,
    name: str,
    call: Callable[[str, dict[str, Any]], Any],
    submit: Callable[[str, dict[str, Any]], Any] | None,
) -> Callable[..., Any]:
    def tool(args: object = NO_ARGS, /, **kwargs: Any) -> Any:
        return call(name, call_arguments(key, args, kwargs))

    def submit_call(args: object = NO_ARGS, /, **kwargs: Any) -> Any:
        """Start the call and return at once; ``.result()`` waits for it."""

        if submit is None:
            raise TypeError(f"tools.{key}.submit() is not available")
        return submit(name, call_arguments(key, args, kwargs))

    tool.__name__ = tool.__qualname__ = key
    submit_call.__name__ = "submit"
    submit_call.__qualname__ = f"{key}.submit"
    tool.submit = submit_call  # type: ignore[attr-defined]
    return tool


class PendingCall:
    """A call that runs while the script goes on: what
    ``tools.<name>.submit(args)`` and a declared global's ``.submit(...)``
    return. ``label`` is how the call is named (``tools.<name>`` or the
    global's name); a tool's error is a ``ToolError``, a global's a
    ``ValueError``."""

    __slots__ = ("_label", "_outcome", "_wait")

    def __init__(self, label: str, wait: Callable[[], Any]) -> None:
        self._label = label
        self._wait = wait
        self._outcome: tuple[bool, Any] | None = None

    def result(self) -> Any:
        """Wait for the call; return what the call itself would return, or
        raise its error again."""

        if self._outcome is None:
            try:
                self._outcome = (True, self._wait())
            except (ToolError, ValueError) as exc:
                output = getattr(exc, "structured_output", _NO_OUTPUT)
                self._outcome = (False, (type(exc), str(exc), output))
        ok, value = self._outcome
        if ok:
            return value
        kind, message, output = value
        error = kind(message)
        if output is not _NO_OUTPUT:
            error.structured_output = output  # type: ignore[union-attr]
        raise error

    def __repr__(self) -> str:
        state = "pending" if self._outcome is None else "settled"
        return f"<{state} call of {self._label}>"


class Tools:
    """The ``tools`` object: ``tools.<identifier>`` and ``tools["<name>"]``
    return a callable for that tool.

    Every attribute that is not a ``__dunder__`` name is a tool, a namespace
    of tools (:class:`ToolNamespace`) or does not exist, so no tool name is
    shadowed by the object's own state. A name that is a tool's but for case
    and punctuation is that tool.
    """

    __slots__ = ("_state",)

    def __init__(
        self,
        keys: dict[str, str],
        listed: Iterable[str],
        call: Callable[[str, dict[str, Any]], Any],
        submit: Callable[[str, dict[str, Any]], Any] | None = None,
        has_api: bool = False,
        pending: Iterable[str] = (),
    ) -> None:
        """``keys`` maps every key to its tool's name; ``listed`` holds the
        ``ALL_TOOLS`` names in order. ``call`` runs a call to its end,
        ``submit`` starts one (``tools.<name>.submit``). ``has_api``: the
        script has ``api()``, which errors then point to. ``pending``: the
        namespaces whose tools may still arrive (:class:`PendingTools`)."""

        object.__setattr__(
            self,
            "_state",
            (dict(keys), tuple(listed), call, submit, has_api, tuple(pending)),
        )

    def __getattribute__(self, name: str) -> Any:
        if is_interpreter_attribute(name):
            # What the interpreter looks up (methods, copying, pickling).
            return object.__getattribute__(self, name)
        try:
            state = object.__getattribute__(self, "_state")
        except AttributeError:
            # An instance made without __init__, as copying makes one.
            raise AttributeError(name) from None
        found = _find_tool(state, name)
        if found is not None:
            return found
        # An explicit name=None stops the interpreter from filling in name
        # and obj, so its own "Did you mean" does not repeat ours.
        raise AttributeError(_unknown_tool(state, name), name=None, obj=None)

    def __reduce__(self) -> Any:
        # Copying reads slots by attribute, which here would look for a tool.
        return type(self), object.__getattribute__(self, "_state")

    def __getitem__(self, key: object) -> Any:
        state = object.__getattribute__(self, "_state")
        if not isinstance(key, str):
            raise TypeError(f"tools[...] takes a tool name, not {type(key).__name__}")
        found = _find_tool(state, key)
        if found is None:
            raise KeyError(_unknown_tool(state, key))
        return found

    def __contains__(self, key: object) -> bool:
        return (
            isinstance(key, str) and key in object.__getattribute__(self, "_state")[0]
        )

    def __iter__(self) -> Any:
        return iter(object.__getattribute__(self, "_state")[1])

    def __len__(self) -> int:
        return len(object.__getattribute__(self, "_state")[1])

    def __dir__(self) -> list[str]:
        return sorted(object.__getattribute__(self, "_state")[1])

    def __repr__(self) -> str:
        listed = object.__getattribute__(self, "_state")[1]
        return f"<tools: {', '.join(listed) or 'none'}>"


def _unknown_tool(state: tuple[Any, ...], name: str) -> str:
    return unknown_tool_message(name, state[1], has_api=state[4])


def _find_tool(state: tuple[Any, ...], name: str) -> Any:
    """The tool ``name`` names (exactly, else but for case and punctuation),
    else the namespace of tools it names, else ``None``."""

    keys, listed, call, submit = state[:4]
    key = name if name in keys else spelled(name, listed)
    if key is not None:
        return _bound_tool(key, keys[key], call, submit)
    return _namespace(state, name)


def _segments(name: str) -> list[str]:
    return [_comparable(part) for part in name.split("__")]


def _namespace(
    state: tuple[Any, ...], prefix: str
) -> ToolNamespace | PendingTools | None:
    """The tools whose names start with the ``__``-separated parts of
    ``prefix``: exactly, else but for case and punctuation when only one
    namespace is spelled so (``mcp__git_hub`` and ``mcp__github`` are two).
    Without any, what may still arrive there."""

    wanted = _segments(prefix)
    if not all(wanted):
        return None
    found: dict[str, dict[str, str]] = {}
    for name in state[1]:
        parts, own = name.split("__"), _segments(name)
        if len(parts) > len(wanted) and own[: len(wanted)] == wanted:
            real = "__".join(parts[: len(wanted)])
            found.setdefault(real, {})["__".join(parts[len(wanted) :])] = name
    if not found:
        return _pending(state, prefix, wanted)
    if prefix not in found and len(found) != 1:
        return None
    members = found.get(prefix) or next(iter(found.values()))
    return ToolNamespace(state, prefix, members)


class ToolNamespace:
    """The tools below a namespace, written as a member: ``tools.a__b.c`` and
    ``tools.a.b.c`` call ``tools.a__b__c`` (Pi's prelude). Never listed in
    ``tools``; calling it says what to call instead."""

    __slots__ = ("_state",)

    def __init__(
        self, state: tuple[Any, ...], prefix: str, members: dict[str, str]
    ) -> None:
        object.__setattr__(self, "_state", (state, prefix, members))

    def __getattribute__(self, name: str) -> Any:
        if is_interpreter_attribute(name):
            return object.__getattribute__(self, name)
        try:
            state, prefix, members = object.__getattribute__(self, "_state")
        except AttributeError:
            raise AttributeError(name) from None
        found = _find_below(state, prefix, members, name)
        if found is not None:
            return found
        message = _unknown_below(state, prefix, members, name)
        raise AttributeError(message, name=None, obj=None)

    def __getitem__(self, key: object) -> Any:
        state, prefix, members = object.__getattribute__(self, "_state")
        if not isinstance(key, str):
            raise TypeError(f"tools[...] takes a tool name, not {type(key).__name__}")
        found = _find_below(state, prefix, members, key)
        if found is None:
            raise KeyError(_unknown_below(state, prefix, members, key))
        return found

    def __call__(self, *_args: Any, **_kwargs: Any) -> Any:
        state, prefix, members = object.__getattribute__(self, "_state")
        shown = f'api("{prefix}") shows' if state[4] else "ALL_TOOLS lists"
        raise TypeError(
            f"tools.{prefix} is a namespace, not a tool: call one of its tools, "
            f"tools.{prefix}.{next(iter(members))}(args). {shown} them."
        )

    def __contains__(self, key: object) -> bool:
        return key in object.__getattribute__(self, "_state")[2]

    def __iter__(self) -> Any:
        return iter(object.__getattribute__(self, "_state")[2])

    def __len__(self) -> int:
        return len(object.__getattribute__(self, "_state")[2])

    def __dir__(self) -> list[str]:
        return sorted(object.__getattribute__(self, "_state")[2])

    def __reduce__(self) -> Any:
        return type(self), object.__getattribute__(self, "_state")

    def __repr__(self) -> str:
        _, prefix, members = object.__getattribute__(self, "_state")
        return f"<tools.{prefix}: {', '.join(members)}>"


def _pending(
    state: tuple[Any, ...], prefix: str, wanted: list[str]
) -> PendingTools | None:
    """What ``prefix`` names at or below a namespace whose tools may still
    arrive, or on the way to one (Pi ``pendingOf``)."""

    spaces = [(name, _segments(name)) for name in state[5]]
    under = [
        (name, own)
        for name, own in spaces
        if len(wanted) > len(own) and wanted[: len(own)] == own
    ]
    if under:
        name, own = max(under, key=lambda each: len(each[1]))
        called = "__".join([name, *prefix.split("__")[len(own) :]])
        return PendingTools(state, prefix, called)
    if any(own[: len(wanted)] == wanted for _, own in spaces):
        return PendingTools(state, prefix, None)
    return None


class PendingTools:
    """A name below a namespace whose tools may still arrive: calling it
    calls that tool, by the namespace's name and the rest as written (the
    host waits for it and matches the spelling). Members are the names below
    it. A name on the way to such a namespace only has members."""

    __slots__ = ("_state",)

    def __init__(self, state: tuple[Any, ...], prefix: str, called: str | None) -> None:
        object.__setattr__(self, "_state", (state, prefix, called))

    def __getattribute__(self, name: str) -> Any:
        if is_interpreter_attribute(name):
            return object.__getattribute__(self, name)
        try:
            state, prefix, called = object.__getattribute__(self, "_state")
        except AttributeError:
            raise AttributeError(name) from None
        if called is not None and name == "submit":
            return getattr(_bound_tool(prefix, called, state[2], state[3]), name)
        found = _find_tool(state, f"{prefix}__{name}")
        if found is None:
            message = f"tools.{prefix}.{name} does not exist."
            raise AttributeError(message, name=None, obj=None)
        return found

    def __getitem__(self, key: object) -> Any:
        state, prefix, _ = object.__getattribute__(self, "_state")
        if not isinstance(key, str):
            raise TypeError(f"tools[...] takes a tool name, not {type(key).__name__}")
        found = _find_tool(state, f"{prefix}__{key}")
        if found is None:
            raise KeyError(f"tools.{prefix}.{key} does not exist.")
        return found

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        state, prefix, called = object.__getattribute__(self, "_state")
        if called is None:
            raise TypeError(
                f"tools.{prefix} is a namespace, not a tool: call one of its "
                f"tools, tools.{prefix}.<tool>(args)."
            )
        return _bound_tool(prefix, called, state[2], state[3])(*args, **kwargs)

    def __reduce__(self) -> Any:
        return type(self), object.__getattribute__(self, "_state")

    def __repr__(self) -> str:
        return f"<tools.{object.__getattribute__(self, '_state')[1]}: not there yet>"


def _find_below(
    state: tuple[Any, ...], prefix: str, members: dict[str, str], name: str
) -> Any:
    key = name if name in members else spelled(name, members)
    if key is not None:
        return _find_tool(state, members[key])
    return _namespace(state, f"{prefix}__{name}")


def _unknown_below(
    state: tuple[Any, ...], prefix: str, members: dict[str, str], name: str
) -> str:
    message = unknown_member_message(f"tools.{prefix}", name, list(members))
    if state[4]:
        message += f' api("{prefix}") shows its tools.'
    return message


def discovery_helpers(
    discover: Callable[[str, dict[str, Any]], Any],
) -> dict[str, Callable[..., Any]]:
    """The script globals that find tools; the host answers every call."""

    def search_tools(
        query: object, limit: object = DEFAULT_SEARCH_LIMIT, namespace: object = None
    ) -> Any:
        """Rank the callable tools; returns ``[{"name", "description"}]``."""

        return discover(
            "search_tools", {"query": query, "limit": limit, "namespace": namespace}
        )

    def describe_tool(name: object, /) -> Any:
        """A tool's description and declaration, or ``None``."""

        return discover("describe_tool", {"name": name})

    def describe_namespace(name: object, /) -> Any:
        """``{"name", "description"?, "instructions"?, "tools"}`` or ``None``."""

        return discover("describe_namespace", {"name": name})

    return {
        "search_tools": search_tools,
        "describe_tool": describe_tool,
        "describe_namespace": describe_namespace,
    }


def _bound_global(
    name: str,
    spread: bool,
    call: Callable[[str, list[Any]], Any],
    submit: Callable[[str, list[Any]], Any],
) -> Callable[..., Any]:
    """A declared global: positional arguments only, all of them sent when
    ``spread``, else the first (DE38a1)."""

    def sent(label: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> list[Any]:
        if kwargs:
            raise TypeError(f"{label}() takes positional arguments only")
        return list(args) if spread else list(args[:1])

    def function(*args: Any, **kwargs: Any) -> Any:
        return call(name, sent(name, args, kwargs))

    def submit_call(*args: Any, **kwargs: Any) -> Any:
        """Start the call and return at once; ``.result()`` waits for it."""

        return submit(name, sent(f"{name}.submit", args, kwargs))

    member = name.rpartition(".")[2]
    function.__name__ = member
    function.__qualname__ = name
    submit_call.__name__ = "submit"
    submit_call.__qualname__ = f"{name}.submit"
    function.submit = submit_call  # type: ignore[attr-defined]
    return function


def unknown_member_message(namespace: str, name: str, members: list[str]) -> str:
    """Pi's text for a namespace member that does not exist: the members
    equal but for case and punctuation, else those that contain the wanted
    name or are contained in it, else all of them (up to 20)."""

    wanted = _comparable(name)
    close = [m for m in members if _comparable(m) == wanted]
    if not close and wanted:
        close = [
            m
            for m in members
            if (known := _comparable(m)) and (wanted in known or known in wanted)
        ]
    message = f"{namespace}.{name} does not exist."
    if close:
        listed = ", ".join(f"{namespace}.{m}" for m in close[:MAX_CLOSE_MATCHES])
        message += f" Did you mean {listed}?"
    elif len(members) <= MAX_LISTED_TOOLS:
        message += f" Available: {', '.join(members)}."
    return f'{message} Check for a member with "{name}" in {namespace}.'


class GlobalNamespace:
    """A namespace of declared globals (``lookup.first``): its members as
    attributes, in declaration order; nothing else can be read or set."""

    __slots__ = ("_state",)

    def __init__(self, name: str, members: dict[str, Callable[..., Any]]) -> None:
        object.__setattr__(self, "_state", (name, dict(members)))

    def __getattribute__(self, name: str) -> Any:
        if is_interpreter_attribute(name):
            return object.__getattribute__(self, name)
        try:
            namespace, members = object.__getattribute__(self, "_state")
        except AttributeError:
            raise AttributeError(name) from None
        key = name if name in members else spelled(name, members)
        if key is not None:
            return members[key]
        raise AttributeError(
            unknown_member_message(namespace, name, list(members)),
            name=None,
            obj=None,
        )

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError(f"{self!r} cannot be changed")

    def __delattr__(self, name: str) -> None:
        raise AttributeError(f"{self!r} cannot be changed")

    def __reduce__(self) -> Any:
        return type(self), object.__getattribute__(self, "_state")

    def __dir__(self) -> list[str]:
        return list(object.__getattribute__(self, "_state")[1])

    def __repr__(self) -> str:
        namespace, members = object.__getattribute__(self, "_state")
        return f"<{namespace}: {', '.join(members)}>"


def bind_globals(
    declarations: Iterable[dict[str, Any]],
    call: Callable[[str, list[Any]], Any],
    submit: Callable[[str, list[Any]], Any],
) -> dict[str, Any]:
    """The script bindings of the declared globals: a function by its name,
    a namespace's members grouped into one :class:`GlobalNamespace`. The
    host checked the names (``host_globals.check_globals``)."""

    bound: dict[str, Any] = {}
    namespaces: dict[str, dict[str, Callable[..., Any]]] = {}
    for declared in declarations:
        name, spread = declared["name"], declared["spread"]
        function = _bound_global(name, spread, call, submit)
        namespace, dot, member = name.partition(".")
        if dot:
            namespaces.setdefault(namespace, {})[member] = function
        else:
            bound[name] = function
    for namespace, members in namespaces.items():
        bound[namespace] = GlobalNamespace(namespace, members)
    return bound


def text_value(value: object) -> str:
    """Strings as-is, anything else as JSON (``repr`` when it is not JSON)."""

    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        return repr(value)


def image_type(data: str) -> str | None:
    """The type the first bytes of base64 ``data`` show, of the formats
    providers accept inline: PNG, JPEG (not JPEG-LS), GIF and WebP.

    Pi's ``IMAGE_SIGNATURES``: a signature starts at byte 0, so its base64 is
    a prefix of the data.
    """

    if data.startswith("iVBORw0KGg"):
        return "image/png"
    if data.startswith("/9j/") and data[4:5] != "9":
        return "image/jpeg"
    if data.startswith(("R0lGODdh", "R0lGODlh")):
        return "image/gif"
    if data.startswith("UklG") and data[12:16] == "RUJQ":
        return "image/webp"
    return None


def is_base64(data: str) -> bool:
    """Whether ``data`` is complete, padded standard base64."""

    body = data.rstrip("=")
    return (
        bool(body)
        and len(data) % 4 == 0
        and len(data) - len(body) <= 2
        and _BASE64_ALPHABET.issuperset(body)
    )


def image_data_url(value: object) -> str:
    """The URL of an ``image()`` argument (Pi ``imageUrl``)."""

    if isinstance(value, str):
        return value
    if not isinstance(value, dict):
        raise TypeError(IMAGE_HELPER_EXPECTS)
    if "image_url" in value:
        if not isinstance(value["image_url"], str):
            raise TypeError(IMAGE_HELPER_EXPECTS)
        return value["image_url"]
    kind = value.get("type")
    if not isinstance(kind, str):
        raise TypeError(IMAGE_HELPER_EXPECTS)
    if kind != "image":
        raise TypeError(f'image only accepts image blocks, got "{kind}"')
    data = value.get("data")
    if not isinstance(data, str) or not data:
        raise TypeError("image expected image block data")
    if data[:5].lower() == "data:":
        return data
    return "data:;base64," + data


def checked_image(value: object) -> tuple[str, str]:
    """The base64 data and detected type of an ``image()`` argument.

    Pi's ``image``: a base64 ``data:`` URL, an ``{"image_url"}`` object or an
    image block. Providers reject a whole request for one bad image, and a
    stored image is sent again on every later turn, so the data is checked
    here: line breaks of wrapped base64 are dropped, and the declared type
    is ignored in favour of the detected one. Anything else raises
    ``TypeError`` in the script.
    """

    url = image_data_url(value)
    if url == "":
        raise TypeError(IMAGE_HELPER_EXPECTS)
    colon = url.find(":")
    scheme = "" if colon == -1 else url[:colon].lower()
    if scheme in ("http", "https"):
        raise TypeError(
            "remote image URLs are not supported in tool outputs. "
            "Pass a base64 data URI instead"
        )
    comma = url.find(",")
    header = [] if comma == -1 else url[colon + 1 : comma].split(";")
    if (
        scheme != "data"
        or comma == -1
        or all(part.lower() != "base64" for part in header[1:])
    ):
        raise TypeError("invalid image output. Pass a base64 data URI instead")
    data = "".join(url[comma + 1 :].split())
    if not is_base64(data):
        raise TypeError(
            "invalid image output. The image data is not valid base64 "
            "(truncated or corrupted?)"
        )
    mime_type = image_type(data)
    if mime_type is None:
        raise TypeError(
            "invalid image output. The image data is not a PNG, JPEG, GIF, "
            "or WebP image"
        )
    return data, mime_type


def image_helper(
    emit: Callable[[str, str], None],
    fail: Callable[[BaseException], None],
    limit: int = MAX_IMAGE_CHARS,
) -> Callable[[object], None]:
    """The script's ``image``: checks its argument, then emits the image.

    All images of one script together may hold ``limit`` characters of
    base64 data. The image that would pass it fails the run (``fail``)
    and then raises ``ValueError``, as Pi's prelude ``output()`` calls
    ``done(false, ...)`` before it throws: a script that catches the error
    cannot go on to succeed.
    """

    shown = 0

    def image(value: object, /) -> None:
        """Add an image to the output: a base64 ``data:`` URL, a dict with
        ``image_url``, or an image block as MCP tools return it."""

        nonlocal shown
        data, mime_type = checked_image(value)
        if shown + len(data) > limit:
            error = ValueError(
                f"the script's images exceeded {limit} characters of base64 "
                "data; show fewer or smaller images"
            )
            fail(error)
            raise error
        shown += len(data)
        emit(data, mime_type)

    return image


def store_json(value: object) -> str:
    """The JSON text ``store()`` keeps for ``value``: compact, non-ASCII as
    is, ``NaN`` and ``Infinity`` refused. Raises ``TypeError``,
    ``ValueError`` or ``RecursionError`` for a value that is not JSON."""

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


class ScriptStore:
    """``store(key, value)`` and ``load(key)`` (Pi's prelude).

    Both are synchronous and work on a snapshot of JSON text: what the host
    read from the session branch (the durable tool: its pinned start) when
    the script started. ``writes()``
    reports what the script changed, for the host to keep when the script
    succeeds. ``store(key, None)`` (or ``store(key)``) deletes a key, which
    is Pi's ``store(key, undefined)``; so ``None`` is never stored at the
    top level, and ``load`` returns ``None`` for a key that is not there.
    Deleting a key the snapshot does not have is no write. A key or a
    value's JSON text holding a surrogate code point is refused with
    ``ValueError`` before anything is recorded (DE37 decision 4).
    """

    __slots__ = ("_chars", "_initial", "_stored", "_writes")

    def __init__(self, snapshot: dict[str, str]) -> None:
        self._stored = dict(snapshot)
        self._initial = frozenset(snapshot)
        # key -> new JSON text, or None for a deleted key; in write order.
        self._writes: dict[str, str | None] = {}
        self._chars = sum(len(key) + len(text) for key, text in snapshot.items())

    def store(self, key: object, value: object = None, /) -> None:
        """Keep ``value`` (any JSON value) under ``key`` for later scripts on
        this branch; ``None`` deletes the key."""

        key = _store_key("store", key)
        _no_surrogates(key)
        previous = len(key) + len(self._stored[key]) if key in self._stored else 0
        if value is None:
            if self._stored.pop(key, None) is not None:
                self._chars -= previous
            if key in self._initial:
                self._writes[key] = None
            else:
                self._writes.pop(key, None)
            return
        try:
            text = store_json(value)
        except (TypeError, ValueError, RecursionError) as exc:
            raise TypeError(
                f"store({_quoted(key)}) value is not JSON-serializable: {exc}"
            ) from None
        _no_surrogates(text)
        if len(text) > MAX_STORE_VALUE_CHARS:
            raise ValueError(
                f"store({_quoted(key)}) value has {len(text)} characters of JSON, "
                f"more than the limit of {MAX_STORE_VALUE_CHARS}. {STORE_HINT}"
            )
        chars = self._chars - previous + len(key) + len(text)
        if chars > MAX_STORE_TOTAL_CHARS:
            raise ValueError(
                "store is full: stored values would exceed "
                f"{MAX_STORE_TOTAL_CHARS} characters of JSON. Delete keys with "
                f"store(key, None). {STORE_HINT}"
            )
        self._stored[key] = text
        self._chars = chars
        self._writes[key] = text

    def load(self, key: object, /) -> Any:
        """The value stored under ``key`` (a fresh copy), or ``None``."""

        text = self._stored.get(_store_key("load", key))
        return None if text is None else json.loads(text)

    def writes(self) -> list[list[str]]:
        """The ``writes`` of a ``done`` message: ``[key, json]`` or ``[key]``."""

        return [
            [key] if text is None else [key, text] for key, text in self._writes.items()
        ]


def _store_key(name: str, key: object) -> str:
    if not isinstance(key, str):
        raise TypeError(f"{name}() key must be a string")
    return key


def _no_surrogates(text: str) -> None:
    """Refuse a key or a value's JSON text holding a code point in
    U+D800-U+DFFF: none survives the wire to the host as written (DE37
    decision 4)."""

    try:
        # Strict UTF-8 encodes every code point but these; ``str.encode``
        # itself, so a ``str`` subclass cannot answer for its value.
        str.encode(text, "utf-8")
    except UnicodeEncodeError:
        raise ValueError(
            "store() keys and values cannot hold surrogate code points"
        ) from None


def _quoted(key: str) -> str:
    return json.dumps(key, ensure_ascii=False)


class TextStream(io.TextIOBase):
    """A ``sys.stdout`` whose every write becomes one ``text`` message."""

    def __init__(self, emit: Callable[[str], None]) -> None:
        super().__init__()
        self._emit = emit

    encoding = "utf-8"

    def writable(self) -> bool:
        return True

    def write(self, s: str) -> int:
        if not isinstance(s, str):
            raise TypeError(f"write() argument must be str, not {type(s).__name__}")
        if s:
            self._emit(s)
        return len(s)


def _print(
    *values: object,
    sep: str | None = " ",
    end: str | None = "\n",
    file: IO[str] | None = None,
    flush: bool = False,
) -> None:
    """``print`` that sends one ``text`` message per call to a :class:`TextStream`."""

    target = sys.stdout if file is None else file
    if not isinstance(target, TextStream):
        _builtin_print(*values, sep=sep, end=end, file=target, flush=flush)
        return
    sep = " " if sep is None else sep
    end = "\n" if end is None else end
    if not isinstance(sep, str) or not isinstance(end, str):
        raise TypeError("sep and end must be None or a string")
    target.write(sep.join(str(value) for value in values) + end)


def _trim(exc_info: Any, seen: set[int]) -> None:
    """Keep only ``<codemode>`` frames in a TracebackException and its chain."""

    import traceback

    if exc_info is None or id(exc_info) in seen:
        return
    seen.add(id(exc_info))
    exc_info.stack = traceback.StackSummary.from_list(
        [frame for frame in exc_info.stack if frame.filename == SCRIPT_FILENAME]
    )
    _trim(exc_info.__cause__, seen)
    _trim(exc_info.__context__, seen)
    for member in exc_info.exceptions or ():
        _trim(member, seen)


def _safe_str(exc: BaseException) -> str:
    try:
        return str(exc)
    except Exception:  # noqa: BLE001 - a script's broken __str__ must not hide its error
        return f"<unprintable {type(exc).__name__}>"


def describe_error(exc: BaseException, stack: Any = None) -> dict[str, str]:
    """Return ``{type, message, traceback}`` with the traceback trimmed to the script.

    ``stack`` (a ``traceback.StackSummary``) stands in for the traceback of
    an exception that is not raised yet: the frames that will raise it.
    """

    import traceback

    exc_info = traceback.TracebackException.from_exception(exc)
    if stack is not None:
        exc_info.stack = stack
    _trim(exc_info, set())
    return {
        "type": type(exc).__name__,
        "message": _safe_str(exc),
        "traceback": "".join(exc_info.format()),
    }


def run_script(code: str, namespace: dict[str, Any]) -> dict[str, Any]:
    """Run ``code`` in ``namespace``; return the ``done`` message."""

    import linecache

    linecache.cache[SCRIPT_FILENAME] = (
        len(code),
        None,
        code.splitlines(keepends=True),
        SCRIPT_FILENAME,
    )
    try:
        # dont_inherit: this module's __future__ imports must not leak into the script.
        exec(compile(code, SCRIPT_FILENAME, "exec", dont_inherit=True), namespace)
    except SystemExit as exc:
        if exc.code is None or exc.code == 0:
            return {"type": "done", "ok": True}
        return _failed(exc, namespace)
    except BaseException as exc:  # noqa: BLE001 - every script failure becomes the done message
        return _failed(exc, namespace)
    return {"type": "done", "ok": True}


def _failed(exc: BaseException, namespace: dict[str, Any]) -> dict[str, Any]:
    try:
        error = describe_error(exc)
    except MemoryError:
        error = None
    # Free what the script allocated (a MemoryError usually still holds it)
    # before formatting again and encoding the reply.
    namespace.clear()
    if error is None:
        try:
            error = describe_error(exc)
        except MemoryError:
            error = {"type": type(exc).__name__, "message": "", "traceback": ""}
    return {"type": "done", "ok": False, "error": error}


def encode(message: dict[str, Any]) -> bytes:
    """One strict JSON line in UTF-8: NaN and Infinity are not JSON and raise
    ValueError. A lone surrogate has no UTF-8 form; a message with one uses
    JSON's ASCII escapes."""

    text = json.dumps(
        message, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    try:
        return (text + "\n").encode()
    except UnicodeEncodeError:
        text = json.dumps(message, separators=(",", ":"), allow_nan=False)
        return (text + "\n").encode()


def _splits_a_pair(value: str, index: int) -> bool:
    """Whether ``value`` has a high and a low surrogate either side of
    ``index``."""

    return (
        "\ud800" <= value[index - 1] <= "\udbff"
        and "\udc00" <= value[index] <= "\udfff"
    )


MAX_FRAME_HEADER = 12


class Wire:
    """The prelude's end of the protocol: raw fds, unbuffered writes."""

    def __init__(
        self, in_fd: int = 0, out_fd: int = 1, deterministic: bool = False
    ) -> None:
        self._deterministic = deterministic
        # Deterministic mode reads frames from the raw fd: a buffered reader
        # would allocate by how the pipe splits the bytes.
        self._in = open(
            in_fd, "rb", buffering=0 if deterministic else -1, closefd=False
        )
        self._in_fd = in_fd
        self._seq = 0
        self._idle_seq = -1
        self._out_fd = out_fd
        self._next_id = 0
        # Requests whose reply has not been read, and replies read for a
        # request nobody waited for yet.
        self._waiting: set[int] = set()
        self._replies: dict[int, dict[str, Any]] = {}
        self._finished = False

    def send(self, message: dict[str, Any]) -> None:
        self._write(encode(message))

    def finish(self, done: dict[str, Any]) -> None:
        """Send the ``done`` line, once: the first outcome is the run's
        (Pi's ``done()``). The host reads nothing after it."""

        if self._finished:
            return
        self._finished = True
        if self._deterministic:
            done = {**done, "during": {"seq": self._seq, "issued": self._next_id}}
        self.send(done)

    def fail(self, error: BaseException) -> None:
        """End the run with ``error`` before the script sees it raised."""

        import traceback

        self.finish(
            {
                "type": "done",
                "ok": False,
                "error": describe_error(error, traceback.extract_stack()),
            }
        )

    def _write(self, line: bytes) -> None:
        data = memoryview(line)
        while data:
            data = data[os.write(self._out_fd, data) :]

    def receive(self) -> dict[str, Any]:
        line = self._frame() if self._deterministic else self._in.readline()
        if not line:
            protocol_failure("the host closed the channel")
        try:
            message = json.loads(line)
        except ValueError:
            protocol_failure("the host sent a line that is not JSON")
        if not isinstance(message, dict):
            protocol_failure("the host sent a line that is not an object")
        return message

    def _frame(self) -> bytearray:
        """One ``<length>\\n<JSON>`` frame: the header byte by byte, the body
        into one buffer of its size."""

        header = b""
        while True:
            byte = os.read(self._in_fd, 1)
            if not byte:
                protocol_failure("the host closed the channel")
            if byte == b"\n" and header:
                break
            if len(header) >= MAX_FRAME_HEADER or not byte.isdigit():
                protocol_failure("the host sent a malformed frame")
            header += byte
        body = bytearray(int(header))
        view = memoryview(body)
        got = 0
        while got < len(body):
            count = self._in.readinto(view[got:])  # type: ignore[attr-defined]
            if not count:
                protocol_failure("the host closed the channel")
            got += count
        return body

    def text(self, value: str, console: bool = False) -> None:
        kind: dict[str, Any] = {"console": True} if console else {}
        start = 0
        while True:
            end = start + TEXT_PIECE_CHARS
            if end < len(value) and _splits_a_pair(value, end):
                # JSON joins an escaped surrogate pair into one character
                # only when both halves are in the same line.
                end -= 1
            if end >= len(value):
                self.send({"type": "text", "value": value[start:], **kind})
                return
            self.send({"type": "text", "value": value[start:end], "more": True, **kind})
            start = end

    def console(self, value: str) -> None:
        self.text(value, console=True)

    def image(self, data: str, mime_type: str) -> None:
        # ``type`` first: the host tells an image line by how it starts.
        self.send({"type": "image", "data": data, "mimeType": mime_type})

    def _request(self, message: dict[str, Any], label: str) -> int:
        """Send one request with the next id; return the id."""

        call_id = self._next_id + 1
        message["id"] = call_id
        try:
            line = encode(message)
        except (TypeError, ValueError) as exc:
            raise TypeError(
                f"{label}() arguments must be JSON serializable: {exc}"
            ) from None
        limit = MAX_CALL_LINE_BYTES if message["type"] == "call" else MAX_LINE_BYTES
        if len(line) > limit:
            raise ValueError(
                f"{label}() arguments are {len(line)} bytes as JSON, more than "
                f"the {limit}-byte limit for one call"
            )
        while len(self._waiting) >= MAX_PENDING_REQUESTS:
            self._read_reply()
        self._next_id = call_id
        self._write(line)
        self._waiting.add(call_id)
        return call_id

    def _read_reply(self) -> None:
        if self._deterministic:
            reply = self._idle_and_receive()
        else:
            reply = self.receive()
        reply_id = reply.get("id")
        if (
            reply.get("type") != "result"
            or type(reply_id) is not int  # bool is an int subclass: True == 1
            or reply_id not in self._waiting
        ):
            protocol_failure("the host sent an unexpected reply to a tool call")
        if self._deterministic:
            seq = reply.get("seq")
            if type(seq) is not int or seq != self._seq + 1:
                protocol_failure("the host sent a result out of order")
            self._seq = seq
        self._waiting.discard(reply_id)
        self._replies[reply_id] = reply

    def _idle_and_receive(self) -> dict[str, Any]:
        """Report ``idle`` and read the next result, with the cyclic garbage
        collector off: once the host has the idle line, the worker's clock
        may already read the next result's time, so no finalizer or weakref
        callback may run (and read it) until the reply is here."""

        enabled = gc.isenabled()
        gc.disable()
        try:
            if self._idle_seq != self._seq:
                self._idle_seq = self._seq
                self.send({"type": "idle", "seq": self._seq, "issued": self._next_id})
            return self.receive()
        finally:
            if enabled:
                gc.enable()

    def _reply(self, call_id: int) -> dict[str, Any]:
        """Wait for the reply to request ``call_id``; replies to other
        requests that arrive first are kept for them."""

        while call_id not in self._replies:
            self._read_reply()
        return self._replies.pop(call_id)

    def _exchange(self, message: dict[str, Any], label: str) -> dict[str, Any]:
        """Send one request with the next id and return its ``result`` line."""

        return self._reply(self._request(message, label))

    def call(self, name: str, args: dict[str, Any]) -> Any:
        return self._call_value(
            name,
            self._exchange(
                {"type": "call", "name": name, "args": args}, f"tools.{name}"
            ),
        )

    def submit_call(self, name: str, args: dict[str, Any]) -> PendingCall:
        call_id = self._request(
            {"type": "call", "name": name, "args": args}, f"tools.{name}.submit"
        )
        return PendingCall(
            f"tools.{name}", lambda: self._call_value(name, self._reply(call_id))
        )

    def _call_value(self, name: str, reply: dict[str, Any]) -> Any:
        ok = reply.get("ok")
        if ok is True and "value" in reply and "text" not in reply:
            return reply["value"]
        if ok is True and "value" not in reply and isinstance(reply.get("text"), str):
            return str(reply["text"])
        if ok is False and isinstance(reply.get("error"), str):
            error = ToolError(reply["error"])
            if "properties" in reply:
                properties = reply["properties"]
                if not isinstance(properties, dict):
                    protocol_failure("the host sent a malformed tool result")
                if "structuredOutput" in properties:
                    error.structured_output = properties["structuredOutput"]  # type: ignore[attr-defined]
            raise error
        protocol_failure("the host sent a malformed tool result")

    def discover(self, name: str, args: dict[str, Any]) -> Any:
        reply = self._exchange({"type": "discover", "name": name, "args": args}, name)
        return self._global_value(reply)

    def global_call(self, name: str, args: list[Any]) -> Any:
        """A declared global's call (DE38a1); answered as a discovery
        helper's."""

        reply = self._exchange({"type": "global", "name": name, "args": args}, name)
        return self._global_value(reply)

    def submit_global(self, name: str, args: list[Any]) -> PendingCall:
        call_id = self._request(
            {"type": "global", "name": name, "args": args}, f"{name}.submit"
        )
        return PendingCall(name, lambda: self._global_value(self._reply(call_id)))

    def _global_value(self, reply: dict[str, Any]) -> Any:
        ok = reply.get("ok")
        if ok is True and "value" in reply:
            return reply["value"]
        if ok is False and isinstance(reply.get("error"), str):
            raise ValueError(reply["error"])
        protocol_failure("the host sent a malformed global result")


def protocol_failure(reason: str) -> NoReturn:
    """End the guest at once; never surfaces as a script outcome."""

    os.write(2, f"codemode prelude: {reason}\n".encode())
    os._exit(EXIT_PROTOCOL)


def _run_request(
    message: dict[str, Any],
) -> tuple[str, list[dict[str, Any]], dict[str, str], list[dict[str, Any]], list[str]]:
    code = message.get("code")
    records = message.get("tools")
    snapshot = message.get("store", {})
    declared = message.get("globals", [])
    pending = message.get("pending", [])
    if (
        message.get("type") != "run"
        or not isinstance(code, str)
        or not isinstance(records, list)
        or not all(
            isinstance(record, dict)
            and all(
                isinstance(record.get(key), str)
                for key in ("name", "id", "description")
            )
            for record in records
        )
        or not isinstance(snapshot, dict)
        or not all(isinstance(text, str) for text in snapshot.values())
        or not isinstance(declared, list)
        or not all(
            isinstance(entry, dict)
            and isinstance(entry.get("name"), str)
            and isinstance(entry.get("spread"), bool)
            for entry in declared
        )
        or not isinstance(pending, list)
        or not all(isinstance(name, str) for name in pending)
    ):
        protocol_failure("the first host message is not a run request")
    return code, records, snapshot, declared, pending


def main() -> None:
    deterministic = sys.argv[1:] == ["deterministic"]
    del sys.argv[1:]
    wire = Wire(deterministic=deterministic)
    code, records, snapshot, declared, pending = _run_request(wire.receive())
    keys, all_tools = tool_table(records)
    stream = TextStream(wire.console)
    empty = io.StringIO()
    # setattr: these names are typed as final/overloaded, but reassigning
    # them is exactly what routes the script's output.
    for name, value in (
        ("stdin", empty),
        ("__stdin__", empty),
        ("stdout", stream),
        ("__stdout__", stream),
        ("stderr", stream),
        ("__stderr__", stream),
    ):
        setattr(sys, name, value)
    setattr(builtins, "print", _print)

    def text(value: object, /) -> None:
        """Emit ``value``: a string as-is, anything else as JSON."""

        wire.text(text_value(value))

    script_store = ScriptStore(snapshot)
    namespace: dict[str, Any] = {
        "__name__": "__main__",
        "__builtins__": builtins,
        "tools": Tools(
            keys,
            [entry["name"] for entry in all_tools],
            wire.call,
            wire.submit_call,
            any(entry["name"] == "api" for entry in declared),
            pending,
        ),
        "ALL_TOOLS": all_tools,
        "text": text,
        "image": image_helper(wire.image, wire.fail),
        "ToolError": ToolError,
        "store": script_store.store,
        "load": script_store.load,
        **discovery_helpers(wire.discover),
        **bind_globals(declared, wire.global_call, wire.submit_global),
    }
    done = run_script(code, namespace)
    # Pi: only a script that succeeded (an early ``sys.exit()`` included)
    # reports its writes; a failed one's are discarded.
    if done["ok"] and (writes := script_store.writes()):
        done["writes"] = writes
    wire.finish(done)


if __name__ == "__main__":
    main()
