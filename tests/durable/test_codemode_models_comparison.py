"""DE38c2: the pinned ``codemode-models-v1`` comparison with Pi durable 1.12.0.

``tests/fixtures/durable/codemode-models-v1.expected.json`` is Pi's capture
(``scripts/durable_reference/cases/codemode-models.mts`` over a verified
reference, phase ``codemode-models-v1``, attested by
``scripts/durable_codemode_models_comparison.py``): the seven cases of Pi's
``test/codemode-models.test.ts`` through the faux chat, the real VM and
Pi's ``test`` provider, and the generic-global restart trace of
``test/codemode.test.ts`` ("journals globals with their results and hands a
replay the recorded ones"). This file runs the same scripts in Python
through the native durable code mode with a deterministic provider of the
same rows and answers, on Memory and SQLite, records the same observations
(the returned value, the unshown-image note, the spill, the image blocks,
the details rows, the provider's request counts and high-water mark, the
paid children with their effective model, outcome and each settlement's
usage, the tools ledger and whether the planted header value appears
anywhere) and compares them with Pi's after the declared differences of
the manifest (``declared_differences``), each projected individually and
each required to change a case it names. Three negative controls break the
native side on purpose (a fifth concurrent start, a leaked header, a
double charge) and must be reported.

See ``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38c2) and
``docs/durable-reference.md`` ("Codemode models comparison").
"""

from __future__ import annotations

import copy
import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest
from test_de38b5_model_children import Ending
from test_de38b6_model_recovery import local_env, stored_blocks
from test_durable_codemode_globals import GlobalAttempts, calls_of, counter
from test_durable_codemode_models import session_on_fixture
from test_durable_codemode_replay import (
    backend_fixture,
    delivered,
    output_of,
    rig_fixture,
)
from test_durable_codemode_tool import (
    GITHUB,
    Echo,
    codemode_result,
    needs_runtime,
    runtime_paths,
    tool_of,
    tool_rows,
)
from test_durable_tool_search import DONE, Host, call, entries

from pipy_harness.native import catalog_types
from pipy_harness.native.catalog import NativeModelCost
from pipy_harness.native.catalog_types import (
    BUILTIN_CLASSIFIER_MODEL_ROWS,
    BUILTIN_IMAGE_MODEL_ROWS,
    NativeClassifierModelSpec,
    NativeImageModelSpec,
    TypedModelCatalog,
)
from pipy_harness.native.durable import (
    codemode_journal,
    codemode_models,
    codemode_output,
    tool_execution,
)
from pipy_harness.native.durable.codemode_tool import (
    CODEMODE_TOOL_NAME,
    CodemodeToolOptions,
    codemode_extension,
)
from pipy_harness.native.durable.generation import USAGE_DOC
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.session_core import CommitCallback, Session
from pipy_harness.native.durable.tool_nested import NESTED_CALL_DOC
from pipy_harness.native.durable.tool_values import read_native_tool_output
from pipy_harness.native.durable.usage_ledger import usage_tree
from pipy_harness.native.model_operations import ModelOperations

__all__ = ["backend_fixture", "rig_fixture", "session_on_fixture"]

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/durable"
EXPECTED = FIXTURES / "codemode-models-v1.expected.json"
MANIFEST = FIXTURES / "codemode-models-v1.manifest.json"
WAIT = 30

# Pi's test rows and answers (``codemode-models.test.ts`` ``modelsChat``).
PLANTED = "c2-planted-header-secret"
USAGE = {
    "input": 10,
    "output": 2,
    "cacheRead": 0,
    "cacheWrite": 0,
    "totalTokens": 12,
    "cost": {
        "input": 0.001,
        "output": 0.0002,
        "cacheRead": 0,
        "cacheWrite": 0,
        "total": 0.0012,
    },
}
PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA"
    "60e6kgAAAABJRU5ErkJggg=="
)
CASES = (
    "catalog",
    "hidden-classify",
    "declared-failure",
    "bad-context",
    "four-at-once",
    "waiter-after-end",
    "images-hidden",
    "images-shown",
)


class OnlyTest:
    """The merged catalog state Pi's chat has for these cases: no chat row
    matters, and only the ``test`` provider is configured."""

    def get_all(self) -> list[Any]:
        return []

    def provider_configured(self, provider: str) -> bool:
        return provider == "test"

    def filter_account_models(self, rows: list[Any]) -> list[Any]:
        return rows


def catalog() -> TypedModelCatalog:
    """Pi's ``judge`` (with its header) and ``painter`` before the built-in
    rows (Pi installs the ``test`` provider beside its built-in ones; no
    case reads an unfiltered list)."""
    return TypedModelCatalog(
        OnlyTest(),
        image_rows=(
            NativeImageModelSpec(
                "test",
                "painter",
                "Painter",
                "test-images",
                base_url="https://example.invalid",
                cost=NativeModelCost(),
                output=("image",),
            ),
            *BUILTIN_IMAGE_MODEL_ROWS,
        ),
        classifier_rows=(
            NativeClassifierModelSpec(
                "test",
                "judge",
                "Judge",
                "test-classifier",
                1000,
                base_url="https://example.invalid",
                cost=NativeModelCost(),
                headers={"authorization": PLANTED},
            ),
            *BUILTIN_CLASSIFIER_MODEL_ROWS,
        ),
    )


class Provider:
    """Pi's ``test`` provider: a declared failure for ``state.fail``, else
    ``answers.good`` true with Pi's ``USAGE``, held at a gate while
    ``held`` (``at_four``: the gate opens 50 ms after four requests run, so
    a fifth would show); one PNG per image request, without usage."""

    def __init__(self) -> None:
        self.cond = threading.Condition()
        self.classify_calls = 0
        self.image_calls = 0
        self.in_flight = 0
        self.max_in_flight = 0
        self.held = False
        self.at_four = False

    def open(self) -> None:
        with self.cond:
            self.held = False
            self.cond.notify_all()

    def classify(self, model: Any, context: Any, options: Any) -> Any:
        head = {
            "api": model.api,
            "provider": model.provider_name,
            "model": model.model_id,
        }
        with self.cond:
            self.classify_calls += 1
            if context["state"].get("fail") is True:
                return {
                    **head,
                    "answers": {},
                    "stopReason": "error",
                    "errorMessage": "quota exceeded",
                    "timestamp": 0,
                }
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            if self.at_four and self.in_flight == 4:
                threading.Timer(0.05, self.open).start()
            self.cond.notify_all()
            deadline = time.monotonic() + WAIT
            while self.held and time.monotonic() < deadline:
                if options.cancel is not None and options.cancel.is_set():
                    break
                self.cond.wait(0.02)
            self.in_flight -= 1
            self.cond.notify_all()
        return {
            **head,
            "answers": {"good": {"value": True}},
            "usage": USAGE,
            "stopReason": "stop",
            "timestamp": 0,
        }

    def generate_images(self, model: Any, context: Any, options: Any) -> Any:
        with self.cond:
            self.image_calls += 1
        return {
            "api": model.api,
            "provider": model.provider_name,
            "model": model.model_id,
            "output": [{"type": "image", "data": PNG, "mimeType": "image/png"}],
            "stopReason": "stop",
            "timestamp": 0,
        }


# -- the scripts: Pi's, in Python --------------------------------------------------------

QUESTION = (
    '{"good": {"type": "bool", "instructions": "?", '
    '"criteria": {"true": "y", "false": "n"}}}'
)
SCRIPTS = {
    "catalog": """\
classifiers = models.get_models_of_type("classifier", "test")
one = models.get_model_of_type("classifier", "test", "judge")
available = models.get_available_of_type("image")
text([[m["id"] for m in classifiers], one["id"], "headers" in one,
      [m["id"] for m in available]])
""",
    "hidden-classify": """\
model = models.get_model_of_type("classifier", "test", "judge")
result = models.classify(model, {
    "state": {"text": "hi"},
    "questions": {"good": {"type": "bool", "instructions": "Is it good?",
                           "criteria": {"true": "yes", "false": "no"}}},
})
found = len(search_tools("classify generate images models"))
described = describe_tool("pi_codemode__models_classify") is not None
text([result["stopReason"], result["answers"]["good"]["value"],
      any("models" in name for name in dir(tools)),
      any("models" in t["name"] for t in ALL_TOOLS), found, described])
""",
    "declared-failure": f"""\
model = models.get_model_of_type("classifier", "test", "judge")
result = models.classify(model, {{"state": {{"fail": True}}, "questions": {QUESTION}}})
text([result["stopReason"], result["errorMessage"]])
""",
    "bad-context": """\
model = models.get_model_of_type("classifier", "test", "judge")
try:
    models.classify(model, {"prompt": "x"})
except ValueError as error:
    text([str(error)])
""",
    "four-at-once": f"""\
model = models.get_model_of_type("classifier", "test", "judge")
context = {{"state": {{}}, "questions": {QUESTION}}}
pending = [models.classify.submit(model, context) for _ in range(8)]
text(len([p.result() for p in pending]))
""",
    # Declared difference ``admission-before-end``: ``hold()`` keeps the
    # script until the four admitted calls run.
    "waiter-after-end": f"""\
model = models.get_model_of_type("classifier", "test", "judge")
context = {{"state": {{}}, "questions": {QUESTION}}}
for _ in range(6):
    models.classify.submit(model, context)
models.get_models_of_type("image")
hold()
text("x" * 60000)
""",
    "images-hidden": """\
model = models.get_model_of_type("image", "test", "painter")
result = models.generate_images(model, {"input": [{"type": "text", "text": "a cat"}]})
text(len(result["output"]))
""",
    "images-shown": """\
model = models.get_model_of_type("image", "test", "painter")
result = models.generate_images(model, {"input": [{"type": "text", "text": "a cat"}]})
image(result["output"][0])
""",
}


def registry(root: Path, provider: Provider, *globals_: Any) -> Registry[Any]:
    value: Registry[Any] = Registry()
    value.install(Extension("tool:echo", tools=(tool_of(Echo(root)),)))
    options = CodemodeToolOptions(
        namespaces=(GITHUB,),
        paths=runtime_paths(root),
        models=catalog(),
        operations=ModelOperations(
            lambda name: name == "test",
            classifiers={"test": provider},
            images={"test": provider},
        ),
        globals=tuple(globals_),
    )
    value.install(codemode_extension(options))
    return value


def _value(text: str) -> Any:
    lines = text.split("\n")
    body = "\n".join(line for line in lines if not line.startswith("Note: ")).strip()
    try:
        return json.loads(body)
    except ValueError:
        return None


def _children(session: Session, settled: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found = []
    for row in tool_rows(session):
        value = row["input"]
        if value.get("kind") != "nested":
            continue
        state = row["state"]
        found.append(
            {
                "key": value["key"],
                "tool": value["call"]["name"],
                "model": value["call"]["arguments"].get("model"),
                "outcome": (
                    state["outcome"]["status"]
                    if state["status"] == "terminal"
                    else state["status"]
                ),
                "settlements": [
                    {"isError": s["isError"], "usage": s["usage"]}
                    for s in settled
                    if s["taskId"] == row["id"]
                ],
            }
        )
    return sorted(found, key=lambda child: int(child["key"][1:]))


def _leaked(session: Session, root: Path, committed: list[bool], *values: Any) -> bool:
    """The planted header value in a stored commit (every document, task
    and entry change), the result, the entries, the tasks or the SQLite
    files."""
    text = json.dumps([values, tool_rows(session)], default=repr)
    if any(committed) or PLANTED in text:
        return True
    return any(PLANTED.encode() in p.read_bytes() for p in root.glob("*.sqlite*"))


def _nested_call(change: Any) -> bool:
    """A changed document of the caller's nested-call family."""
    return hasattr(change, "value") and (
        change.record.to_tree()["kind"] == NESTED_CALL_DOC.kind
    )


def _settlement(value: Any) -> dict[str, Any] | None:
    """A child's result as its settlement commit writes it to the caller's
    nested-call document (``{taskId, result: {taskId, output}}``, retired
    with the caller): the stored output's error flag and usage."""
    result = value.get("result") if isinstance(value, dict) else None
    if not isinstance(result, dict) or "output" not in result:
        return None
    _, outcome = read_native_tool_output(result["output"])
    usage = outcome.result.usage
    return {
        "taskId": result["taskId"],
        "isError": outcome.result.is_error,
        "usage": None if usage is None else usage_tree(usage),
    }


def _watch(
    session: Session, committed: list[bool], settled: list[dict[str, Any]]
) -> None:
    """Every stored commit: whether it holds the planted header value, and
    each child's settlement as it is committed (Pi's driver follows the
    same commits)."""

    def observe(publication: Any) -> None:
        for change in publication.changes:
            if hasattr(change, "to_tree"):  # a task, entry or table write
                value = change.to_tree()
            elif hasattr(change, "value"):  # a document's new value and ops
                value = [change.value.thaw(), change.ops.thaw()]
            else:  # a retirement or a copy
                value = repr(change)
            if PLANTED in json.dumps(value, default=repr):
                committed.append(True)
            # Only the nested-call family holds a child's settlement, as
            # Pi's driver matches ``pi.tool.nested-call`` (review round 2).
            if _nested_call(change):
                if (found := _settlement(value[0])) is not None:
                    settled.append(found)

    session.observe_commits(CommitCallback(observe))


def run_case(
    name: str,
    session: Session,
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any]:
    """One of Pi's cases through the native durable code mode, observed as
    the Pi driver observes it."""
    provider = Provider()
    globals_: list[Any] = []
    committed: list[bool] = []
    settled: list[dict[str, Any]] = []
    if name == "four-at-once":
        provider.held = provider.at_four = True
    if name == "waiter-after-end":
        provider.held = True
        real_files = codemode_output.output_files

        def slow(env: Any, commit: Any, cancel: Any = None) -> Any:
            write = real_files(env, commit, cancel)
            opened: list[bool] = []

            def first(file: str, data: Any) -> Any:
                if not opened:
                    # Pi's SlowTempFiles: the gate opens while the output
                    # spills, then the spill waits 100 ms, in which the four
                    # calls end. A busy machine needs longer for them, so the
                    # spill waits for their ends.
                    opened.append(True)
                    provider.open()
                    deadline = time.monotonic() + 60
                    while len(settled) < 4 and time.monotonic() < deadline:
                        time.sleep(0.01)
                return write(file, data)

            return first

        monkeypatch.setattr(codemode_journal, "output_files", slow)
        ending = Ending(session, "end", lambda: provider.in_flight == 4)
        globals_.append(ending.global_)
    host = Host(
        session,
        root,
        [call(CODEMODE_TOOL_NAME, {"code": SCRIPTS[name]}, "s1"), DONE],
        registry(root, provider, *globals_),
    )
    # A local execution environment (after the host: it binds its own), so
    # a spilled output and a shown image are saved.
    local_env(session, root, monkeypatch)
    _watch(session, committed, settled)
    cid = host.create()
    host.submit(cid)
    result = codemode_result(session, cid)
    text = output_of(result)
    blocks = stored_blocks(result)
    details = json.loads(json.dumps(result.details))
    found = session.snapshot(USAGE_DOC, conversation_id=cid)
    ledger: Any = None if found is None else found.value.thaw()
    spend = {} if ledger is None else dict(ledger.get("tools", {}))
    observed = {
        "value": _value(text),
        "note": next(
            (line for line in text.split("\n") if line.startswith("Note: ")), None
        ),
        "spilled": "[Full output: " in text,
        "imageBlocks": sum(1 for block in blocks if block["type"] == "image"),
        "isError": result.is_error,
        "rows": [
            {
                "id": row["id"],
                "name": row["name"],
                "status": row["status"],
                **({"error": row["error"]} if "error" in row else {}),
            }
            for row in details["calls"]
        ],
        "requests": {
            "classify": provider.classify_calls,
            "images": provider.image_calls,
            "maxInFlight": provider.max_in_flight,
        },
        "children": _children(session, settled),
        "spend": spend,
    }
    observed["leaked"] = _leaked(
        session,
        root,
        committed,
        result.content.value,
        blocks,
        details,
        entries(session, cid),
    )
    return observed


# -- the generic-global restart trace --------------------------------------------------

RESTART = """\
n = next()
tools.echo({"v": 1})
text([n, next()])
"""


def run_restart(rig: Any, root: Path) -> dict[str, Any]:
    """Pi's ``next`` counter, the attempt cut after its first answer was
    delivered (Pi closes the Harness while the script waits in a tool) and
    rerun with a replacement executor (``100 +`` its own count)."""
    before: dict[str, int] = {}

    def between(_api: Any) -> None:
        before["first"] = len(calls_of(root, "next"))
        before["replacement"] = len(calls_of(root, "next-v2"))

    port = GlobalAttempts(
        root,
        delivered(1),
        [counter(root)],
        [counter(root, offset=100, log="next-v2")],
        between,
    )
    result = rig.run(RESTART, port)
    return {
        "status": "done",
        "value": json.loads(output_of(result)),
        "isError": result.is_error,
        "beforeRestart": before,
        "executors": {
            "first": len(calls_of(root, "next")),
            "replacement": len(calls_of(root, "next-v2")),
        },
    }


# -- the declared differences and the comparison ---------------------------------------


def manifest() -> dict[str, Any]:
    return dict(json.loads(MANIFEST.read_text()))


def expected() -> dict[str, Any]:
    return dict(json.loads(EXPECTED.read_text()))


def _rounded(value: Any) -> Any:
    """JSON numbers as one type (Pi writes ``0``, native ``0.0``), rounded
    to 12 digits: the cost sums may run in another settlement order."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return round(float(value), 12)
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_rounded(item) for item in value]
    return value


def _internal_names(difference: dict[str, Any], observed: dict[str, Any]) -> None:
    names = difference["map"]
    observed["spend"] = {names.get(k, k): v for k, v in observed["spend"].items()}
    for child in observed["children"]:
        child["tool"] = names.get(child["tool"], child["tool"])


def _public_names(difference: dict[str, Any], observed: dict[str, Any]) -> None:
    names = difference["map"]
    for row in observed["rows"]:
        row["name"] = names.get(row["name"], row["name"])


def _effective_model(_difference: dict[str, Any], observed: dict[str, Any]) -> None:
    for child in observed["children"]:
        model = child["model"]
        if isinstance(model, dict):
            child["model"] = {"provider": model["provider"], "id": model["id"]}


def _refusal_outcome(difference: dict[str, Any], observed: dict[str, Any]) -> None:
    for child in observed["children"]:
        if child["outcome"] == difference["pi"]:
            child["outcome"] = difference["native"]


def _error_spelling(difference: dict[str, Any], observed: dict[str, Any]) -> None:
    """The rows' errors and the messages the script returned."""

    def respell(text: str) -> str:
        for old, new in difference["replace"]:
            text = text.replace(old, new)
        return text

    for row in observed["rows"]:
        if "error" in row:
            row["error"] = respell(row["error"])
    if isinstance(observed["value"], list):
        observed["value"] = [
            respell(item) if isinstance(item, str) else item
            for item in observed["value"]
        ]


PROJECTIONS: dict[str, Callable[[dict[str, Any], dict[str, Any]], None]] = {
    "internal-names": _internal_names,
    "public-names": _public_names,
    "effective-model": _effective_model,
    "refusal-outcome": _refusal_outcome,
    "error-spelling": _error_spelling,
}


def project(difference: dict[str, Any], observed: dict[str, Any]) -> None:
    """Apply one declared difference's projection to Pi's observation of a
    case it names, in place."""
    PROJECTIONS[difference["projection"]](difference, observed)


def projected(pi: dict[str, Any], skip: str | None = None) -> dict[str, Any]:
    """Pi's observations with every declared projection (but ``skip``)."""
    value = copy.deepcopy(pi)
    for difference in manifest()["declared_differences"]:
        if difference.get("projection") is None or difference["id"] == skip:
            continue
        for case in difference["cases"]:
            project(difference, value["cases"][case])
    return value


def differences(left: Any, right: Any, path: str = "") -> list[str]:
    """The paths at which two observations differ (types included)."""
    if isinstance(left, dict) and isinstance(right, dict):
        found: list[str] = []
        for key in sorted(set(left) | set(right)):
            if key not in left or key not in right:
                found.append(f"{path}.{key}")
            else:
                found.extend(differences(left[key], right[key], f"{path}.{key}"))
        return found
    if isinstance(left, list) and isinstance(right, list):
        if len(left) != len(right):
            return [f"{path}[len]"]
        found = []
        for index, (a, b) in enumerate(zip(left, right, strict=True)):
            found.extend(differences(a, b, f"{path}[{index}]"))
        return found
    if type(left) is not type(right) or left != right:
        return [path]
    return []


def compare_case(case: str, native: dict[str, Any]) -> list[str]:
    pi = projected(expected())["cases"][case]
    return differences(_rounded(pi), _rounded(native), case)


# -- the tests ---------------------------------------------------------------------------


def test_the_manifest_declares_each_difference_once_with_its_owner():
    """Every declared difference is its own record: an id, the spec
    decision that owns it, what Pi and native do, the scripts it changes
    and either a projection with the cases whose observations it changes
    or no case (the difference is not observable in these cases; its own
    slice's tests pin it)."""
    declared = manifest()["declared_differences"]
    ids = [d["id"] for d in declared]
    assert len(ids) == len(set(ids)), ids
    for difference in declared:
        assert set(difference) >= {
            "id",
            "owner",
            "pi_side",
            "native_side",
            "cases",
            "scripts",
        }
        assert difference["owner"].startswith("DE")
        assert difference["pi_side"] and difference["native_side"]
        assert set(difference["scripts"]) <= {*CASES, "restart"}
        if difference.get("projection") is None:
            assert difference["cases"] == [], difference["id"]
        else:
            assert difference["cases"], difference["id"]
            assert set(difference["cases"]) <= set(CASES)


def test_each_projection_changes_every_case_it_names():
    """A projection that changes nothing hides nothing and is not declared
    (as DE37d's projections)."""
    pi = expected()
    for difference in manifest()["declared_differences"]:
        if difference.get("projection") is None:
            continue
        for case in difference["cases"]:
            before = copy.deepcopy(pi["cases"][case])
            after = copy.deepcopy(before)
            project(difference, after)
            assert after != before, (difference["id"], case)


def test_the_capture_has_pis_seven_cases_and_the_restart_trace():
    """Pi's own assertions hold in the capture (the oracle is Pi's)."""
    pi = expected()
    assert sorted(pi["cases"]) == sorted(CASES)
    cases = pi["cases"]
    assert cases["catalog"]["value"] == [["judge"], "judge", False, ["painter"]]
    assert cases["hidden-classify"]["value"] == ["stop", True, False, False, 0, False]
    assert cases["hidden-classify"]["spend"]["pi.codemode.models.classify"]["cost"][
        "total"
    ] == pytest.approx(0.0012)
    assert cases["declared-failure"]["value"] == ["error", "quota exceeded"]
    assert cases["bad-context"]["requests"]["classify"] == 0
    (message,) = cases["bad-context"]["value"]
    assert "context.state must be an object" in message
    assert "Expected context:" in message
    assert cases["four-at-once"]["value"] == 8
    assert cases["four-at-once"]["requests"] == {
        "classify": 8,
        "images": 0,
        "maxInFlight": 4,
    }
    assert cases["waiter-after-end"]["spilled"] is True
    assert cases["waiter-after-end"]["requests"]["classify"] == 4
    assert cases["images-hidden"]["note"].startswith(
        "Note: models.generateImages() returned 1 image "
    )
    assert cases["images-shown"]["note"] is None
    assert cases["images-shown"]["imageBlocks"] == 1
    assert not any(case["leaked"] for case in cases.values())
    assert pi["restart"]["value"] == [1, 101]
    assert pi["restart"]["executors"] == {"first": 1, "replacement": 1}


@needs_runtime
@pytest.mark.parametrize("case", CASES)
def test_native_matches_pis_capture(session_on, tmp_path, monkeypatch, case):
    """Each case on Memory and SQLite equals Pi's observation after the
    declared projections: results and details in order, stopped waiters,
    request counts and the high-water mark, image presence and note,
    structured errors, redaction and each child's spend."""
    native = run_case(case, session_on, tmp_path, monkeypatch)
    found = compare_case(case, native)
    assert found == [], "\n".join([*found, json.dumps(native, indent=1)])


@needs_runtime
def test_the_generic_global_restart_trace_matches_pis(rig, tmp_path):
    """Pi's ``next`` counter across a restart: the replay answers the
    journaled call without an executor, the new call runs the
    replacement."""
    native = run_restart(rig, tmp_path)
    assert differences(expected()["restart"], native, "restart") == []


# -- negative controls: each must be reported --------------------------------------------


@needs_runtime
@pytest.mark.parametrize("backend", ["memory"])
def test_a_fifth_concurrent_start_is_reported(session_on, tmp_path, monkeypatch):
    monkeypatch.setattr(codemode_journal, "MAX_CONCURRENT_MODEL_CALLS", 5)
    native = run_case("four-at-once", session_on, tmp_path, monkeypatch)
    assert "four-at-once.requests.maxInFlight" in compare_case("four-at-once", native)


@needs_runtime
@pytest.mark.parametrize("backend", ["memory"])
def test_a_leaked_header_is_reported(session_on, tmp_path, monkeypatch):
    real = catalog_types.public_model_info

    def leaking(row: Any) -> dict[str, Any]:
        return {**real(row), "headers": dict(getattr(row, "headers", None) or {})}

    monkeypatch.setattr(codemode_models, "public_model_info", leaking)
    native = run_case("catalog", session_on, tmp_path, monkeypatch)
    found = compare_case("catalog", native)
    assert "catalog.leaked" in found and "catalog.value[2]" in found


@needs_runtime
@pytest.mark.parametrize("backend", ["memory"])
def test_a_double_charge_is_reported(session_on, tmp_path, monkeypatch):
    real = tool_execution.add_usage

    def twice(ledger: Any, key: str, usage: Any, bucket: str = "models") -> None:
        real(ledger, key, usage, bucket)
        if bucket == "tools":
            real(ledger, key, usage, bucket)

    monkeypatch.setattr(tool_execution, "add_usage", twice)
    native = run_case("hidden-classify", session_on, tmp_path, monkeypatch)
    found = compare_case("hidden-classify", native)
    assert "hidden-classify.spend.pi_codemode__models_classify.cost.total" in found


def test_only_nested_call_documents_count_as_settlements():
    """Another document holding a ``result.output`` is neither counted nor
    decoded, and its planted value is still found (review round 2)."""

    class Doc:
        def __init__(self, kind: str, value: Any) -> None:
            tree = {"kind": kind}
            self.record = type("R", (), {"to_tree": lambda _self: tree})()
            self.value = type("V", (), {"thaw": lambda _self: value})()
            self.ops = type("V", (), {"thaw": lambda _self: []})()

    callbacks: list[Any] = []
    session = type("S", (), {"observe_commits": lambda _s, cb: callbacks.append(cb)})
    committed: list[bool] = []
    settled: list[dict[str, Any]] = []
    _watch(cast(Session, session()), committed, settled)
    other = {"result": {"taskId": 1, "output": "not a tool output"}, "h": PLANTED}
    publication = type("P", (), {"changes": [Doc("ext.other", other)]})()
    callbacks[0].advance(publication, None)
    assert committed == [True] and settled == []
