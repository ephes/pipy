"""DE38a2: the model catalog reads of durable codemode scripts.

Pi durable 1.5.0 (pin ``f9a26365``) ``src/codemode/models.ts``
(``CATALOG_GLOBALS``, ``catalogCall``, ``toModelInfo``) and
``src/codemode/codemode.ts`` (``callGlobal``), and the catalog case of
``test/codemode-models.test.ts`` ("reads the model catalog without
credentials in headers"): ``models.get_models_of_type``,
``get_available_of_type`` and ``get_model_of_type`` are declared globals of
the ``models`` namespace, pinned in the start; each live call reads the
host's catalog as it is then and journals the answer before the script sees
it; a replay answers from the journal, a later read sees a changed catalog.
The answers are public rows: no base URL, headers, compatibility data or
credential. Memory and SQLite through an in-process rerun; SQLite reopened
after a SIGKILL between an answer's journal commit and its delivery. See
``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38a2).
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from test_durable_codemode_globals import (
    CHILD,
    GlobalAttempts,
    die,
    journal_of,
    read_journal,
)
from test_durable_codemode_replay import (
    backend_fixture,
    entries_after,
    output_of,
    rig_fixture,
    stored_docs,
)
from test_durable_codemode_tool import (
    GITHUB,
    TESTS_DIR,
    Echo,
    codemode_result,
    needs_runtime,
    runs,
    runtime_paths,
    tool_of,
    tool_rows,
)
from test_durable_tool_search import DONE, Host, call
from test_tool_boundaries import isolated

from pipy_harness.native.auth_store import AuthStore
from pipy_harness.native.catalog import NativeModelCost, build_builtin_catalog
from pipy_harness.native.catalog_state import ProviderCatalogState
from pipy_harness.native.catalog_types import (
    NativeClassifierModelSpec,
    NativeImageModelSpec,
    TypedModelCatalog,
    public_model_info,
)
from pipy_harness.native.codemode.host_globals import CodemodeGlobal
from pipy_harness.native.durable import codemode_journal
from pipy_harness.native.durable.codemode_docs import GLOBALS
from pipy_harness.native.durable.codemode_models import catalog_globals
from pipy_harness.native.durable.codemode_tool import (
    CODEMODE_TOOL_NAME,
    CodemodeToolOptions,
    codemode_extension,
)
from pipy_harness.native.durable.registry import Extension, Registry
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

__all__ = ["backend_fixture", "rig_fixture"]

# Planted in every place a credential or transport detail can sit: the
# answers, the stored documents, the inputs of nested calls, the output,
# errors and inspection must never show it.
MARK = "PLANTED-SECRET"
# The built-in ``xai`` chat rows: a provider without auth until a key is
# stored.
XAI = [row.model_id for row in build_builtin_catalog().models_for("xai")]
API_START = {"name": "api", "spread": True}
MODEL_GLOBALS_START = [
    {"name": "models.get_models_of_type", "spread": True},
    {"name": "models.get_available_of_type", "spread": True},
    {"name": "models.get_model_of_type", "spread": True},
]


def write_catalog(root: Path, *, more: bool = False) -> None:
    """``acme`` is configured (its key in ``models.json``) with credentials
    in its URL and headers; the built-in ``xai`` has no key until
    :func:`login`."""
    acme_models: list[dict[str, Any]] = [
        {
            "id": "Acme-One",
            "name": "Acme One",
            "headers": {
                "Authorization": f"Bearer {MARK}-mauth",
                "X-Model": f"{MARK}-mh",
            },
            "reasoning": True,
            "input": ["text", "image"],
            "contextWindow": 1000,
            "maxTokens": 100,
        },
        {"id": "acme-two"},
    ]
    if more:
        acme_models.append({"id": "acme-three"})
    (root / "models.json").write_text(
        json.dumps(
            {
                "providers": {
                    "acme": {
                        "baseUrl": f"https://{MARK}-user@acme.example/v1?key={MARK}-q",
                        "apiKey": f"{MARK}-key",
                        "api": "openai-completions",
                        "headers": {"X-Tenant": f"{MARK}-ph"},
                        "models": acme_models,
                    },
                }
            }
        )
    )


def login(root: Path) -> None:
    (root / "auth.json").write_text(
        json.dumps({"xai": {"type": "api_key", "key": f"{MARK}-stored"}})
    )


def catalog_state(root: Path) -> ProviderCatalogState:
    if not (root / "models.json").exists():
        write_catalog(root)
    return ProviderCatalogState(
        models_json_path=root / "models.json",
        auth_store=AuthStore(path=root / "auth.json"),
        env={"PIPY_TEST_ENV_KEY": f"{MARK}-env"},
        openai_codex_auth_path=root / "codex.json",
    )


def typed_catalog(state: Any) -> TypedModelCatalog:
    return TypedModelCatalog(
        state,
        image_rows=(
            NativeImageModelSpec(
                "acme",
                "painter",
                "Painter",
                "test-images",
                base_url=f"https://{MARK}-iu@paint.example",
                output=("image",),
                headers={"X-Image": f"{MARK}-ih"},
            ),
            NativeImageModelSpec("zeta", "brush", "Brush", "test-images"),
        ),
        classifier_rows=(
            NativeClassifierModelSpec(
                "acme",
                "judge",
                "Judge",
                "test-classifier",
                1000,
                base_url=f"https://{MARK}-cu@judge.example",
                cost=NativeModelCost(input=0.5),
                headers={"authorization": f"{MARK}-ch"},
                compat={"secret": f"{MARK}-compat"},
            ),
            # A built-in provider without auth.
            NativeClassifierModelSpec(
                "xai", "grader", "Grader", "test-classifier", 500
            ),
        ),
    )


def assert_unmarked(*values: Any) -> None:
    for value in values:
        text = value if isinstance(value, str) else json.dumps(value, default=repr)
        assert MARK not in text, text


def assert_file_unmarked(root: Path) -> None:
    """The SQLite files as bytes: the database and its write-ahead log."""
    for path in root.glob("*.sqlite*"):
        assert MARK.encode() not in path.read_bytes(), path


# -- every read through the guest --------------------------------------------------------

READS = """\
def ids(rows):
    return [m["provider"] + "/" + m["id"] for m in rows]

def error(read, *args):
    try:
        read(*args)
    except ValueError as raised:
        return str(raised)
    return "no error"

out = {}
out["chat_acme"] = ids(models.get_models_of_type("chat", "acme"))
out["chat_all"] = len(models.get_models_of_type("chat")) > 10
out["image"] = ids(models.get_models_of_type("image"))
out["classifier"] = ids(models.get_models_of_type("classifier", None))
out["available_image"] = ids(models.get_available_of_type("image"))
out["available_classifier"] = ids(models.get_available_of_type("classifier"))
out["available_chat_acme"] = ids(models.get_available_of_type("chat", "acme"))
out["available_chat_xai"] = ids(models.get_available_of_type("chat", "xai"))
out["empty"] = models.get_models_of_type("classifier", "nobody")
out["one"] = models.get_model_of_type("chat", "acme", "Acme-One")
out["judge"] = models.get_model_of_type("classifier", "acme", "judge")
out["painter"] = models.get_model_of_type("image", "acme", "painter")
out["provider_case"] = models.get_model_of_type("chat", "ACME", "Acme-One")
out["id_case"] = models.get_model_of_type("chat", "acme", "acme-one")
out["missing"] = models.get_model_of_type("image", "acme", "nope")
out["other_type"] = models.get_model_of_type("image", "acme", "judge")
out["errors"] = [
    error(models.get_models_of_type, "video"),
    error(models.get_models_of_type),
    error(models.get_available_of_type, "chat", 3),
    error(models.get_model_of_type, "chat", "acme/Acme-One"),
    error(models.get_model_of_type, "sound", "acme", "x"),
]
listed = models.get_models_of_type("chat", "acme")
listed[0]["id"] = "changed"
listed.append("extra")
out["detached"] = ids(models.get_models_of_type("chat", "acme"))
out["echo"] = tools.echo({"v": models.get_model_of_type("classifier", "acme", "judge")})
out["submitted"] = models.get_model_of_type.submit("image", "zeta", "brush").result()["id"]
text(out)
"""

TYPE_HINT = 'Use "chat", "image", or "classifier".'
EXPECTED_ERRORS = [
    f'Unknown model type "video". {TYPE_HINT}',
    f"Unknown model type None. {TYPE_HINT}",
    "provider must be a string",
    "models.get_model_of_type(type, provider, id) expects three strings, got "
    "(a string, a string). The provider and the id are separate arguments, for "
    'example models.get_model_of_type("classifier", "typesafe", "jev-latest").',
    f'Unknown model type "sound". {TYPE_HINT}',
]


def models_registry(
    root: Path, models: Any, globals_: Sequence[CodemodeGlobal] = ()
) -> Registry[Any]:
    value: Registry[Any] = Registry()
    value.install(Extension("tool:echo", tools=(tool_of(Echo(root)),)))
    options = CodemodeToolOptions(
        namespaces=(GITHUB,),
        paths=runtime_paths(root),
        models=models,
        globals=tuple(globals_),
    )
    value.install(codemode_extension(options))
    return value


def models_host(session: Session, root: Path, code: str, models: Any) -> Host:
    return Host(
        session,
        root,
        [call(CODEMODE_TOOL_NAME, {"code": code}), DONE],
        models_registry(root, models),
    )


@pytest.fixture(name="session_on")
def session_on_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, backend: str):
    isolated(monkeypatch, tmp_path)
    from pipy_harness.native.durable.memory import MemoryStorage

    session = Session(
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="create")
    )
    yield session
    session.close(timeout=10)


@needs_runtime
def test_a_script_reads_the_typed_catalog_through_the_tool(
    session_on, tmp_path, monkeypatch, backend
):
    """Pi's catalog case and more: all three reads for every type, with
    and without a provider, auth-filtered, exact-case misses, an empty
    list, a missing id, invalid arguments, detached values, a submit, and a
    catalog row handed to a tool."""
    seen: dict[str, list[Any]] = {"start": [], "journal": []}

    def observe(event: str, value: Any) -> None:
        if event in seen:
            seen[event].append(value)

    monkeypatch.setattr(codemode_journal, "_observe", observe)
    models = typed_catalog(catalog_state(tmp_path))
    host = models_host(session_on, tmp_path, READS, models)
    cid = host.create()
    host.submit(cid)
    result = codemode_result(session_on, cid)
    assert not result.is_error, result.content.value
    out = json.loads(output_of(result))
    assert out["chat_acme"] == ["acme/Acme-One", "acme/acme-two"]
    assert out["chat_all"] is True
    assert out["image"] == ["acme/painter", "zeta/brush"]
    assert out["classifier"] == ["acme/judge", "xai/grader"]
    assert out["available_image"] == ["acme/painter"]
    assert out["available_classifier"] == ["acme/judge"]
    assert out["available_chat_acme"] == ["acme/Acme-One", "acme/acme-two"]
    assert out["available_chat_xai"] == []
    assert out["empty"] == []
    assert out["one"] == {
        "id": "Acme-One",
        "name": "Acme One",
        "api": "openai-completions",
        "provider": "acme",
        "type": "chat",
        "input": ["text", "image"],
        "cost": {"input": 0.0, "output": 0.0, "cacheRead": 0.0, "cacheWrite": 0.0},
        "reasoning": True,
        "contextWindow": 1000,
        "maxTokens": 100,
    }
    assert out["judge"] == {
        "id": "judge",
        "name": "Judge",
        "api": "test-classifier",
        "provider": "acme",
        "type": "classifier",
        "input": ["text"],
        "cost": {"input": 0.5, "output": 0.0, "cacheRead": 0.0, "cacheWrite": 0.0},
        "contextWindow": 1000,
    }
    assert out["painter"]["type"] == "image" and out["painter"]["output"] == ["image"]
    for miss in ("provider_case", "id_case", "missing", "other_type"):
        assert out[miss] is None, miss
    assert out["errors"] == EXPECTED_ERRORS
    assert out["detached"] == ["acme/Acme-One", "acme/acme-two"]
    assert out["submitted"] == "brush"
    assert out["echo"].startswith("echo ")
    # The start pins the three declarations after the discovery helpers.
    (start,) = seen["start"]
    assert start["globals"] == [
        *({"name": n} for n in GLOBALS),
        API_START,
        *MODEL_GLOBALS_START,
    ]
    # Each read is journaled with its positional arguments and answer.
    entries = seen["journal"][-1]["entries"]
    reads = [e["global"] for e in entries if "global" in e]
    assert reads[0]["name"] == "models.get_models_of_type"
    assert reads[0]["args"] == ["chat", "acme"]
    assert reads[0]["outcome"]["ok"] is True
    assert reads[0]["outcome"]["value"][0] == out["one"]
    assert {
        "name": "models.get_model_of_type",
        "args": ["chat", "ACME", "Acme-One"],
        "outcome": {"ok": True, "value": None},
    } in reads
    assert {
        "name": "models.get_models_of_type",
        "args": ["video"],
        "outcome": {"ok": False, "message": EXPECTED_ERRORS[0]},
    } in reads
    # A catalog read has no call row; the echo does.
    details = json.loads(json.dumps(result.details)) if result.details else {}
    assert [row["name"] for row in details.get("calls", [])] == ["echo"]
    # Nothing planted reaches the guest, the journal, the start, the nested
    # call's input, the output, the stored documents or inspection.
    nested = [row["input"] for row in tool_rows(session_on)]
    inspected = [r.to_tree() for r in host.open().inspect()]
    assert_unmarked(out, seen, nested, result.content.value, inspected)
    if backend == "sqlite":
        session_on.close(timeout=10)
        assert_file_unmarked(tmp_path)


# -- the snapshot: replay keeps the answer, a later read sees the change -----------------

SNAPSHOT = """\
first = [m["id"] for m in models.get_available_of_type("chat", "xai")]
h = tools.echo({"v": 1})
again = [m["id"] for m in models.get_available_of_type("chat", "xai")]
listed = [m["id"] for m in models.get_models_of_type("chat", "acme")]
text([first, h, again, listed])
"""


@needs_runtime
def test_a_replay_answers_the_journaled_snapshot_and_a_later_read_is_fresh(
    rig, tmp_path
):
    """Cut after the first answer's journal commit, before its delivery;
    the catalog and the auth change before the rerun: the replay answers
    the old snapshot without reading the catalog, the reads after the
    catch-up see the change."""
    state = catalog_state(tmp_path)
    reads: list[str] = []

    class Counted(TypedModelCatalog):
        def available_of_type(self, *args: Any, **kwargs: Any) -> Any:
            reads.append(phase())
            return super().available_of_type(*args, **kwargs)

    models = Counted(state)
    seen: dict[str, Any] = {}

    def between(api: Any) -> None:
        seen.update(stored_docs(api))
        write_catalog(tmp_path, more=True)
        login(tmp_path)
        state.refresh()

    port = GlobalAttempts(
        tmp_path, entries_after(1), catalog_globals(models), None, between
    )

    def phase() -> str:
        return port.phase

    result = rig.run(SNAPSHOT, port)
    assert not result.is_error, result.content.value
    assert json.loads(output_of(result)) == [
        [],
        "echo 1",
        XAI,
        ["Acme-One", "acme-two", "acme-three"],
    ]
    (entry,) = seen["journal"]["entries"]
    assert entry["global"] == {
        "name": "models.get_available_of_type",
        "args": ["chat", "xai"],
        "outcome": {"ok": True, "value": []},
    }
    assert seen["run"]["start"]["globals"][len(GLOBALS) :] == MODEL_GLOBALS_START
    # The first attempt read once; the rerun read only after the catch-up.
    assert reads == ["first", "rerun"]
    assert port.of("rerun", "delivered")[0] == (1, 1)
    assert runs(tmp_path) == ["1"]
    entries = sorted(journal_of(port, "rerun"), key=lambda e: e["id"])
    assert [m["id"] for m in entries[2]["global"]["outcome"]["value"]] == XAI
    assert_unmarked(seen, port.events, result.content.value)


# -- cancellation ------------------------------------------------------------------------


@needs_runtime
def test_an_availability_read_ends_with_the_script(rig, tmp_path):
    """Review round 1: a read waiting in the first provider's auth check
    when the attempt is cut returns once the call is stopped; the next
    provider is not checked and nothing is journaled. The rerun reads
    again."""
    state = catalog_state(tmp_path)
    checked: list[tuple[str, str]] = []
    cancels: list[threading.Event] = []

    class Watched(TypedModelCatalog):
        def available_of_type(
            self, *args: Any, cancel: Any = None, **kwargs: Any
        ) -> Any:
            cancels.append(cancel)
            return super().available_of_type(*args, cancel=cancel, **kwargs)

    real = state.provider_configured
    stopped: list[bool] = []

    def provider_configured(provider: str) -> bool:
        checked.append((port.phase, provider))
        if port.phase == "first" and provider == "acme":
            port.cut_now()
            stopped.append(cancels[-1].wait(30))
        return real(provider)

    state.provider_configured = provider_configured  # type: ignore[method-assign]
    rows = typed_catalog(state)
    watched = Watched(state, rows.image_rows, rows.classifier_rows)
    port = GlobalAttempts(tmp_path, lambda _e, _v: False, catalog_globals(watched))
    result = rig.run('text(models.get_available_of_type("image"))\n', port)
    assert not result.is_error, result.content.value
    assert port.first_cut
    assert stopped == [True]
    # The first attempt stopped inside the read: one check, no answer.
    assert [p for p in checked if p[0] == "first"] == [("first", "acme")]
    assert all(not value["entries"] for value in port.of("first", "journal"))
    assert port.of("first", "delivered") == []
    # The rerun read the catalog again and answered.
    assert [p for p in checked if p[0] == "rerun"] == [
        ("rerun", "acme"),
        ("rerun", "zeta"),
    ]
    assert json.loads(output_of(result)) == [public_model_info(rows.image_rows[0])]


# -- SIGKILL between the answer's journal commit and its delivery (SQLite) ---------------


def child_main(root: Path) -> None:
    """The host process the test kills after the first answer's journal
    commit, before the script sees it."""

    def observe(event: str, value: Any) -> None:
        if event == "journal" and value["entries"]:
            die()

    codemode_journal._observe = observe
    session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
    models = typed_catalog(catalog_state(root))
    host = models_host(session, root, SNAPSHOT, models)
    host.submit(host.create())
    raise AssertionError("the cut was not reached")


MODELS_CHILD = CHILD.replace(
    "from test_durable_codemode_globals import child_main\n"
    "child_main(Path(sys.argv[2]), sys.argv[3], sys.argv[4])",
    "from test_durable_codemode_models import child_main\n"
    "child_main(Path(sys.argv[2]))",
)


@needs_runtime
def test_a_sigkill_after_the_answers_journal_commit_replays_the_old_snapshot(
    tmp_path, monkeypatch
):
    import signal
    import sqlite3
    from contextlib import closing

    isolated(monkeypatch, tmp_path)
    assert "child_main(Path(sys.argv[2]))" in MODELS_CHILD
    child = subprocess.run(
        [sys.executable, "-c", MODELS_CHILD, str(TESTS_DIR), str(tmp_path)],
        timeout=120,
        capture_output=True,
        text=True,
        check=False,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr[-4000:]
    with closing(sqlite3.connect(tmp_path / "session.sqlite")) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    # The task's documents are live: the answer is journaled, not delivered.
    run, journal = read_journal(tmp_path / "session.sqlite")
    assert "result" not in run
    assert run["start"]["globals"][len(GLOBALS) :] == [API_START, *MODEL_GLOBALS_START]
    (entry,) = journal["entries"]
    assert entry["global"]["outcome"] == {"ok": True, "value": []}
    assert_unmarked(run, journal)
    assert_file_unmarked(tmp_path)
    # The catalog and the auth change before the reopen.
    write_catalog(tmp_path, more=True)
    login(tmp_path)
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")
    )
    try:
        host = models_host(
            session, tmp_path, SNAPSHOT, typed_catalog(catalog_state(tmp_path))
        )
        scheduler = host.open()
        generation = next(
            r for r in scheduler.inspect() if r.to_tree()["kind"] == "pi.generation"
        )
        import asyncio

        record = asyncio.run(asyncio.wait_for(scheduler.await_task(generation.id), 60))
        tree: dict[str, Any] = record.to_tree()
        assert tree["state"]["outcome"]["status"] == "completed"
        result = codemode_result(session, tree["conversationId"])
        inspected = [r.to_tree() for r in scheduler.inspect()]
        nested = [row["input"] for row in tool_rows(session)]
    finally:
        session.close(timeout=10)
    assert not result.is_error, result.content.value
    assert json.loads(output_of(result)) == [
        [],
        "echo 1",
        XAI,
        ["Acme-One", "acme-two", "acme-three"],
    ]
    assert runs(tmp_path) == ["1"]
    assert_unmarked(result.content.value, inspected, nested)
    assert_file_unmarked(tmp_path)


# -- declarations ------------------------------------------------------------------------


def test_without_a_catalog_the_tool_declares_no_model_globals(tmp_path):
    from pipy_harness.native.durable.codemode_tool import DurableCodemodeTool

    assert DurableCodemodeTool(CodemodeToolOptions()).globals == ()
    models = typed_catalog(catalog_state(tmp_path))
    tool = DurableCodemodeTool(CodemodeToolOptions(models=models))
    assert [g.name for g in tool.globals] == [g["name"] for g in MODEL_GLOBALS_START]
    # A host global may not take the namespace, with or without a catalog.
    with pytest.raises(ValueError, match="Invalid global name"):
        DurableCodemodeTool(
            CodemodeToolOptions(
                models=models,
                globals=(CodemodeGlobal("models.get_models_of_type", lambda a, c: 1),),
            )
        )
