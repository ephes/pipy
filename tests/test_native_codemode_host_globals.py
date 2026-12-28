"""DE38a1: declared host globals in the deterministic Python guest.

Pi pi-codemode (pin ``f9a26365``) ``src/runtime/execution.ts``
(``checkGlobals``), ``src/runtime/prelude-source.ts`` (``caller``) and
``test/sandbox.test.ts`` ("globals"): a declaration is ``{name, spread}``;
a name is a function or one namespace plus member; duplicates, reserved
and built-in names and a function/namespace conflict are refused before
the guest starts. A spread global sends its positional arguments, any
other its first one. Pipy sends both as the positional list (an omitted
argument ``[]``, ``None`` ``[None]``), calls run blocking or with
``.submit()`` in the tool calls' id sequence, an error raises
``ValueError`` and a namespace names its members when a script reads one
that does not exist. A wire name the run did not declare is a protocol
violation. See ``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38a1).
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
from codemode_driver import REAL_RUNTIME, real_runtime_skip_reason

from pipy_harness.native.codemode import prelude
from pipy_harness.native.codemode.deterministic import (
    HostCall,
    Outcome,
    ScriptRun,
    start_script,
)
from pipy_harness.native.codemode.host_globals import (
    NO_ARGUMENT,
    RESERVED_GLOBALS,
    DeclaredGlobal,
    check_globals,
    executor_arguments,
)
from pipy_harness.native.codemode.outcome import ErrorKind, ScriptOutcome
from pipy_harness.native.codemode.runtime import RUNTIME_PIN, CodemodePaths

STARTED_AT = 1_768_471_200_000
WAIT = 60.0
needs_runtime = pytest.mark.skipif(
    real_runtime_skip_reason() is not None, reason=str(real_runtime_skip_reason())
)


@pytest.fixture(scope="module")
def paths(tmp_path_factory: pytest.TempPathFactory) -> CodemodePaths:
    root = tmp_path_factory.mktemp("codemode-globals")
    (root / "runtime").mkdir()
    (root / "runtime" / RUNTIME_PIN.dir_name).symlink_to(REAL_RUNTIME)
    return CodemodePaths(root)


def run(
    paths: CodemodePaths,
    code: str,
    declared: tuple[DeclaredGlobal, ...],
    answer: Callable[[HostCall], Outcome],
    tools: tuple[str, ...] = (),
) -> tuple[ScriptOutcome, list[HostCall]]:
    """Run ``code``, answering each call at once in arrival order."""
    calls: list[HostCall] = []
    holder: list[ScriptRun] = []
    seq = [0]
    lock = threading.Lock()

    def on_call(call: HostCall) -> None:
        with lock:
            calls.append(call)
            seq[0] += 1
            number = seq[0]
        while not holder:
            time.sleep(0.001)
        holder[0].deliver(number, STARTED_AT + 1000 * number, call.id, answer(call))

    from pipy_harness.native.codemode.deterministic import DeclaredTool

    started = start_script(
        code,
        started_at=STARTED_AT,
        seed=1,
        on_call=on_call,
        tools=[DeclaredTool(name) for name in tools],
        globals=declared,
        paths=paths,
    )
    holder.append(started)
    return started.outcome.result(timeout=WAIT), calls


def echo_args(call: HostCall) -> Outcome:
    if call.target == "tool":
        return Outcome.of(call.args.get("v"))
    if call.args and call.args[0] == "fail":
        return Outcome.error("no such thing")
    return Outcome.of(call.args)


def output(outcome: ScriptOutcome) -> list[Any]:
    """Each ``text()`` item, JSON parsed when it is JSON."""
    assert outcome.error is None, outcome.error
    items: list[Any] = []
    for item in outcome.output:
        try:
            items.append(json.loads(str(item)))
        except ValueError:
            items.append(str(item))
    return items


# -- declarations ------------------------------------------------------------------


def test_valid_declarations_pass():
    """A Python built-in such as Pi's ``next`` may be declared: it shadows
    the built-in in the script's namespace only."""
    declared = (
        DeclaredGlobal("next"),
        DeclaredGlobal("lookup.first", spread=False),
        DeclaredGlobal("lookup.all", spread=True),
        DeclaredGlobal("Counter2"),
        DeclaredGlobal("len.x"),
    )
    assert check_globals(declared) is None


@pytest.mark.parametrize(
    "name",
    [
        "a.b.c",
        "a.",
        ".a",
        "",
        "not-valid",
        "a.not-valid",
        "tools",
        "tools.x",
        "ALL_TOOLS",
        "text",
        "image",
        "store",
        "store.x",
        "load",
        "ToolError",
        "search_tools",
        "describe_tool",
        "describe_namespace",
        "models",
        "models.list",
        "class",
        "ns.class",
        "None",
        "_private",
        "ns._private",
        "__dunder__",
        "ünïcode",
        "1abc",
        "ns.1abc",
    ],
)
def test_invalid_and_reserved_names_are_refused(name):
    """Pi ``checkGlobals``: one namespace plus member at most, identifiers
    only, reserved guest bindings refused; pipy also refuses Python
    keywords, private names and the ``models`` namespace."""
    with pytest.raises(ValueError, match=r'^Invalid global name "'):
        check_globals((DeclaredGlobal(name),))


def test_duplicates_and_namespace_conflicts_are_refused():
    with pytest.raises(ValueError, match='Global "next" is already registered'):
        check_globals((DeclaredGlobal("next"), DeclaredGlobal("next", spread=True)))
    with pytest.raises(
        ValueError, match='Global "ns" conflicts with the namespace "ns"'
    ):
        check_globals((DeclaredGlobal("ns"), DeclaredGlobal("ns.member")))
    with pytest.raises(
        ValueError, match='Global "ns" conflicts with the namespace "ns"'
    ):
        check_globals((DeclaredGlobal("ns.member"), DeclaredGlobal("ns")))
    with pytest.raises(ValueError, match="spread must be a bool"):
        check_globals((DeclaredGlobal("next", spread=1),))  # type: ignore[arg-type]


def test_the_reserved_names_are_the_preludes_bindings_and_models():
    assert set(prelude.GUEST_BINDINGS) == {
        "tools",
        "ALL_TOOLS",
        "text",
        "image",
        "ToolError",
        "store",
        "load",
        *prelude.DISCOVERY_NAMES,
    }
    # `api` and `models` are bound by a host that declares them.
    assert RESERVED_GLOBALS == frozenset(prelude.GUEST_BINDINGS) | {"api", "models"}


def test_executor_arguments_tell_absent_from_none():
    assert executor_arguments([], spread=False) is NO_ARGUMENT
    assert executor_arguments([None], spread=False) is None
    assert executor_arguments([{"a": 1}], spread=False) == {"a": 1}
    assert executor_arguments([], spread=True) == []
    assert executor_arguments([None, 2], spread=True) == [None, 2]
    assert repr(NO_ARGUMENT) == "NO_ARGUMENT"
    assert not NO_ARGUMENT


def test_start_script_refuses_invalid_declarations_before_any_worker(paths):
    with pytest.raises(ValueError, match="Invalid global name"):
        start_script(
            "pass",
            started_at=STARTED_AT,
            seed=1,
            on_call=lambda call: None,
            globals=(DeclaredGlobal("tools"),),
            paths=paths,
        )


# -- the guest ---------------------------------------------------------------------

CALLS = """\
a = plain()
b = plain(None)
c = plain({"k": 1}, "ignored")
d = spread()
e = spread(1, None, "x")
f = lookup.first("q")
g = lookup.all("a", "b")
text([a, b, c, d, e, f, g])
"""


@needs_runtime
def test_spread_sends_the_positional_list_and_plain_sends_the_first(paths):
    """Pi "groups namespaced globals and spreads arguments on request": a
    plain global sends its first argument only, as a one-item list, an
    omitted one as ``[]``; a spread global sends every argument."""
    declared = (
        DeclaredGlobal("plain"),
        DeclaredGlobal("spread", spread=True),
        DeclaredGlobal("lookup.first"),
        DeclaredGlobal("lookup.all", spread=True),
    )
    outcome, calls = run(paths, CALLS, declared, echo_args)
    assert [(c.id, c.target, c.name, c.args) for c in calls] == [
        (1, "global", "plain", []),
        (2, "global", "plain", [None]),
        (3, "global", "plain", [{"k": 1}]),
        (4, "global", "spread", []),
        (5, "global", "spread", [1, None, "x"]),
        (6, "global", "lookup.first", ["q"]),
        (7, "global", "lookup.all", ["a", "b"]),
    ]
    assert output(outcome) == [
        [[], [None], [{"k": 1}], [], [1, None, "x"], ["q"], ["a", "b"]]
    ]


INTERLEAVED = """\
first = tools.echo({"v": 1})
pending = counter.submit()
found = search_tools("echo", limit=1)
second = tools.echo.submit({"v": 2})
text([first, pending.result(), pending.result(), found, second.result(), repr(pending)])
"""


@needs_runtime
def test_globals_share_the_id_sequence_with_tools_and_discovery(paths):
    """A tool call, a submitted global, a discovery helper and a submitted
    tool call are ids 1 to 4; ``.result()`` returns the same value again."""

    def answer(call: HostCall) -> Outcome:
        if call.target == "tool":
            return Outcome.of(call.args["v"])
        if call.name == "counter":
            return Outcome.of(41)
        return Outcome.of(["found"])

    outcome, calls = run(
        paths, INTERLEAVED, (DeclaredGlobal("counter"),), answer, tools=("echo",)
    )
    assert [(c.id, c.target, c.name) for c in calls] == [
        (1, "tool", "echo"),
        (2, "global", "counter"),
        (3, "global", "search_tools"),
        (4, "tool", "echo"),
    ]
    assert calls[1].args == []
    # Pi "exposes globals as top-level functions without recording them as
    # calls": the run's call records are the tool calls.
    assert [record.name for record in outcome.calls] == ["echo", "echo"]
    assert calls[2].args == {"query": "echo", "limit": 1, "namespace": None}
    assert output(outcome) == [[1, 41, 41, ["found"], 2, "<settled call of counter>"]]


ERRORS = """\
try:
    plain("fail")
except ValueError as error:
    text(f"raised {type(error).__name__}: {error}")
pending = plain.submit("fail")
for _ in range(2):
    try:
        pending.result()
    except ValueError as error:
        text(f"again {error}")
try:
    plain(x=1)
except TypeError as error:
    text(str(error))
try:
    plain.submit(x=1)
except TypeError as error:
    text(str(error))
try:
    plain(float("nan"))
except TypeError as error:
    text("not JSON" if "JSON serializable" in str(error) else str(error))
text(plain())
"""


@needs_runtime
def test_an_error_raises_value_error_and_keywords_are_refused(paths):
    outcome, calls = run(paths, ERRORS, (DeclaredGlobal("plain"),), echo_args)
    assert output(outcome) == [
        "raised ValueError: no such thing",
        "again no such thing",
        "again no such thing",
        "plain() takes positional arguments only",
        "plain.submit() takes positional arguments only",
        "not JSON",
        [],
    ]
    # Refused before anything was sent: the ids stay consecutive.
    assert [c.id for c in calls] == [1, 2, 3]


NAMESPACE = """\
results = [type(lookup).__name__, sorted(dir(lookup)), "first" in dir(lookup)]
try:
    lookup.firs
except AttributeError as error:
    results.append(str(error))
try:
    lookup.other
except AttributeError as error:
    results.append(str(error))
try:
    lookup.extra = 1
except AttributeError as error:
    results.append("frozen")
results.append(callable(plain) and callable(plain.submit))
results.append(repr(lookup))
text(results)
"""


@needs_runtime
def test_a_namespace_names_its_members_and_cannot_be_changed(paths):
    """Pi "names the members of a namespace when a script reads one that
    does not exist"."""
    declared = (
        DeclaredGlobal("plain"),
        DeclaredGlobal("lookup.first"),
        DeclaredGlobal("lookup.all", spread=True),
    )
    outcome, calls = run(paths, NAMESPACE, declared, echo_args)
    assert calls == []
    (line,) = output(outcome)
    assert line == (
        [
            "GlobalNamespace",
            ["all", "first"],
            True,
            "lookup.firs does not exist. Did you mean lookup.first? "
            'Check for a member with "firs" in lookup.',
            "lookup.other does not exist. Available: first, all. "
            'Check for a member with "other" in lookup.',
            "frozen",
            True,
            "<lookup: first, all>",
        ]
    )


@needs_runtime
@pytest.mark.parametrize(
    ("line", "declared"),
    [
        (b'{"type":"global","id":1,"name":"undeclared","args":[]}', ()),
        (b'{"type":"global","id":1,"name":"plain","args":{}}', ("plain",)),
        (b'{"type":"global","id":1,"name":"search_tools","args":[]}', ()),
    ],
)
def test_an_undeclared_or_malformed_global_line_is_a_protocol_violation(
    paths, line, declared
):
    code = f"import os, time\nos.write(1, {line!r} + b'\\n')\ntime.sleep(5)\n"
    outcome, calls = run(
        paths, code, tuple(DeclaredGlobal(name) for name in declared), echo_args
    )
    assert calls == []
    assert outcome.error is not None
    assert outcome.error.kind is ErrorKind.SANDBOX
    assert "global" in outcome.error.message


@needs_runtime
def test_a_run_without_declarations_has_no_extra_bindings(paths):
    outcome, _calls = run(
        paths,
        "text(sorted(k for k in globals() if not k.startswith('_')))",
        (),
        echo_args,
    )
    assert output(outcome) == [sorted(prelude.GUEST_BINDINGS)]
