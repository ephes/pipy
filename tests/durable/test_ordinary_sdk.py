"""DE44c: the ordinary SDK factories under the durable session policy.

``create_product_session`` and ``open_product_session`` read
``PIPY_DURABLE_DEFAULT`` once and route through the DE44a selector. Under
the durable policy a new ephemeral session runs on the durable product over
Memory; an existing durable store opens durably under either value. The
returned object keeps the ordinary ``ProductSession`` contract (blocking
``submit`` returning a ``CodingSessionResultSnapshot``, immutable snapshots,
observer events, close). Capabilities the durable product cannot bind yet
refuse by name before any effect. SQLite evidence comes from fresh
processes: the ordinary writer is SIGKILLed after admission and after the
run's terminal commit, and the explicit durable SDK recovers the committed
run.
"""

from __future__ import annotations

import signal
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from generation_support import SPEC, Wire
from sqlite_child_support import Child
from test_product_process import PROGRAM, SUPPORT
from tool_support import CountedWire, counts

from pipy_harness import sdk
from pipy_harness.models import HarnessStatus
from pipy_harness.native.agent import AgentEvent
from pipy_harness.native.agent.events import AgentRunCompleted, AgentRunStarted
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.coding.state import CodingSessionResultSnapshot
from pipy_harness.native.durable import generation
from pipy_harness.native.models import ProviderResult
from pipy_harness.native.session_policy import DurableDefaultInvalid
from pipy_harness.native.session_tree import NativeSessionTree
from pipy_harness.native.tools.registry import production_tool_registry

ENV = "PIPY_DURABLE_DEFAULT"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))
    # DE44h: the legacy reference unless a test sets 1 (absent is durable).
    monkeypatch.setenv(ENV, "0")


@pytest.fixture
def workspace(tmp_path):
    path = tmp_path / "work"
    path.mkdir()
    return path


def profile(root, wire):
    return sdk.DurableProviderProfile(
        SPEC,
        auth_path=root / "auth" / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )


class Recording:
    """An ordinary tool-capable provider with the durable fixture's name."""

    name = "openai"
    model_id = "gpt-test"
    supports_tool_calls = True

    def __init__(self):
        self.requests = []

    def complete(self, request, **_kwargs):
        self.requests.append(request)
        now = datetime.now(UTC)
        return ProviderResult(
            status=HarnessStatus.SUCCEEDED,
            provider_name=self.name,
            model_id=self.model_id,
            started_at=now,
            ended_at=now,
            final_text="done",
        )


class Sink:
    def __init__(self):
        self.events = []

    def emit(self, event):
        self.events.append(event)


def record_requests(monkeypatch):
    """The provider requests the durable generation sends."""
    seen = []
    real = generation.execute_provider  # type: ignore[attr-defined]

    async def execute(provider, request, *args, **kwargs):
        seen.append(request)
        return await real(provider, request, *args, **kwargs)

    monkeypatch.setattr(generation, "execute_provider", execute)
    return seen


def _registry(root):
    from tool_support import Keyed

    from pipy_harness.native.durable.tool_execution import ToolRegistration

    port = Keyed(root)
    return {"keyed": ToolRegistration(port, "fixture.keyed", "1")}


def tree_bytes(root):
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        # The lease file records each acquisition, refused or not; opening
        # SQLite may leave empty side files.
        if p.is_file() and p.suffix != ".lock" and p.stat().st_size
    }


def texts(messages):
    return [m.content.value for m in messages]


def session_files(root):
    return sorted(
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.suffix in (".sqlite", ".jsonl") or p.name.endswith(("-wal", "-shm"))
    )


def is_durable(session):
    return isinstance(session, sdk.ProductSession) and type(session) is not (
        sdk.ProductSession
    )


# -- the switch -----------------------------------------------------------------


def test_invalid_switch_refuses_both_factories_before_any_file(
    tmp_path, workspace, monkeypatch
):
    monkeypatch.setenv(ENV, "yes")
    wire = Wire()
    with pytest.raises(DurableDefaultInvalid):
        sdk.create_product_session(
            workspace=workspace, provider=profile(tmp_path, wire)
        )
    with pytest.raises(DurableDefaultInvalid):
        sdk.open_product_session(
            workspace=workspace,
            session_path=tmp_path / "product.sqlite",
            provider=profile(tmp_path, wire),
        )
    assert wire.calls == [] and session_files(tmp_path) == []


def test_legacy_policy_keeps_the_ordinary_lifetime(tmp_path, workspace, monkeypatch):
    # DE44h: only 0 keeps it; the variable absent is durable.
    monkeypatch.setenv(ENV, "0")
    provider = Recording()
    with sdk.create_product_session(workspace=workspace, provider=provider) as session:
        assert type(session) is sdk.ProductSession
        session.submit("first")
    assert len(provider.requests) == 1
    # A durable profile is no live provider for the legacy executor.
    with pytest.raises(TypeError, match="PIPY_DURABLE_DEFAULT=1"):
        sdk.create_product_session(
            workspace=workspace, provider=profile(tmp_path, Wire())
        )
    assert session_files(tmp_path) == []


# -- ephemeral durable sessions (Memory) --------------------------------------------


def test_durable_policy_runs_an_ephemeral_session_on_memory(
    tmp_path, workspace, monkeypatch
):
    monkeypatch.setenv(ENV, "1")
    wire = Wire()
    sink = Sink()
    diagnostics = []
    with sdk.create_product_session(
        workspace=workspace,
        provider=profile(tmp_path, wire),
        tools={},
        observer=sink,
        diagnostic_sink=diagnostics.append,
    ) as session:
        assert is_durable(session)
        empty = session.snapshot()
        assert empty.messages == () and empty.user_turn_count == 0
        first = session.submit("first")
        assert isinstance(first, CodingSessionResultSnapshot)
        assert (first.provider_name, first.model_id) == ("openai", "gpt-test")
        assert texts(first.messages) == ["first", "done"]
        assert first.user_turn_count == 1
        second = session.submit("second\nline")
        assert texts(second.messages) == ["first", "done", "second\nline", "done"]
        assert second.user_turn_count == 2
        # Snapshots are immutable values: the first one is unchanged.
        assert texts(first.messages) == ["first", "done"]
        assert session.snapshot() == second
    # Readable after close; later submissions refuse like the ordinary facade.
    assert session.snapshot() == second
    with pytest.raises(RuntimeError, match="closed"):
        session.submit("late")
    assert len(wire.calls) == 2
    assert all(isinstance(event, AgentEvent) for event in sink.events)
    assert sum(isinstance(e, AgentRunStarted) for e in sink.events) == 2
    assert sum(isinstance(e, AgentRunCompleted) for e in sink.events) == 2
    assert diagnostics == []
    # Memory only: no session file anywhere.
    assert session_files(tmp_path) == []


def test_operations_are_confined_to_the_construction_thread(
    tmp_path, workspace, monkeypatch
):
    monkeypatch.setenv(ENV, "1")
    with sdk.create_product_session(
        workspace=workspace, provider=profile(tmp_path, Wire()), tools={}
    ) as session:
        failures = []

        def other():
            try:
                session.submit("from another thread")
            except RuntimeError as error:
                failures.append(str(error))

        thread = threading.Thread(target=other)
        thread.start()
        thread.join(10)
        assert failures and "construction thread" in failures[0]
        # cancel is the one call allowed from any thread; idle it is inert.
        canceller = threading.Thread(target=session.cancel)
        canceller.start()
        canceller.join(10)
        assert texts(session.submit("after").messages) == ["after", "done"]


def test_cancel_from_another_thread_aborts_the_running_submission(
    tmp_path, workspace, monkeypatch
):
    monkeypatch.setenv(ENV, "1")
    wire = Wire()
    wire.release.clear()
    sink = Sink()
    with sdk.create_product_session(
        workspace=workspace, provider=profile(tmp_path, wire), tools={}, observer=sink
    ) as session:
        marked = []

        def cancel():
            assert wire.entered.wait(10)
            session.cancel()
            # Release the provider only once the abort mark is committed.
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not marked:
                page = session._sync.inspect()
                marked.extend(t for t in page.tasks if t.reason == "abort_requested")
            wire.release.set()

        canceller = threading.Thread(target=cancel)
        canceller.start()
        result = session.submit("first")
        canceller.join(10)
        assert not canceller.is_alive() and marked
        assert texts(result.messages)[0] == "first" and "done" not in texts(
            result.messages
        )
        [completed] = [e for e in sink.events if isinstance(e, AgentRunCompleted)]
        # The lifetime stays usable after the aborted run.
        assert texts(session.submit("again").messages)[-2:] == ["again", "done"]
    assert len(wire.calls) == 2


UNSUPPORTED = {
    "provider": lambda root, ws: {"provider": Recording()},
    # Plain ports carry no recovery identity; None (the built-in tools) and
    # ToolRegistration values are bound (DE44i, test_ordinary_tool_stops.py).
    "tools": lambda root, ws: {"tools": dict(production_tool_registry())},
    # DE44l bound the extension options; DE44m binds ``settings`` and the
    # remaining ``resources`` (test_ordinary_start.py); DE38c1 binds
    # ``codemode`` (test_durable_codemode_host.py).
    "tool_search": lambda root, ws: {"tool_search": True},
}


@pytest.mark.parametrize("name", sorted(UNSUPPORTED))
def test_durable_policy_refuses_unbound_capabilities_by_name(
    tmp_path, workspace, monkeypatch, name
):
    monkeypatch.setenv(ENV, "1")
    wire = Wire()
    arguments = {
        "workspace": workspace,
        "provider": profile(tmp_path, wire),
        "tools": {},
    }
    arguments.update(UNSUPPORTED[name](tmp_path, workspace))
    with pytest.raises(sdk.DurableOrdinaryUnsupported) as refused:
        sdk.create_product_session(**arguments)
    assert refused.value.capability == name.split("-")[0]
    assert "PIPY_DURABLE_DEFAULT=0" in str(refused.value)
    assert wire.calls == [] and session_files(tmp_path) == []


def test_unbound_session_controls_refuse_and_keep_the_lifetime(
    tmp_path, workspace, monkeypatch
):
    monkeypatch.setenv(ENV, "1")
    wire = Wire()
    (workspace / "notes.txt").write_text("private")
    with sdk.create_product_session(
        workspace=workspace, provider=profile(tmp_path, wire), tools={}
    ) as session:
        # DE44m: commands resolve as in the ordinary SDK (DE44t: file
        # references too, test_file_references_send_the_ordinary_sdk_requests).
        assert session.new_session().refusal == "ephemeral_source"
        assert wire.calls == []
        assert texts(session.submit("still usable").messages) == [
            "still usable",
            "done",
        ]


def test_injected_tree_keeps_the_legacy_writer_under_the_durable_policy(
    tmp_path, workspace, monkeypatch
):
    monkeypatch.setenv(ENV, "1")
    tree = NativeSessionTree.create(workspace, session_dir=tmp_path / "trees")
    provider = Recording()
    with sdk.create_product_session(
        workspace=workspace, provider=provider, tree=tree
    ) as session:
        assert type(session) is sdk.ProductSession
        session.submit("into the tree")
    assert tree.path is not None and "into the tree" in tree.path.read_text()
    assert len(provider.requests) == 1


@pytest.mark.parametrize("tools", [{}, None], ids=["no-tools", "builtin"])
def test_provider_request_matches_the_ordinary_session(
    tmp_path, workspace, monkeypatch, tools
):
    (workspace / "AGENTS.md").write_text("Project rule: be brief.\n")
    ordinary = Recording()
    with sdk.create_product_session(
        workspace=workspace, provider=ordinary, tools=tools
    ) as session:
        session.submit("compare me")
    [expected] = ordinary.requests

    monkeypatch.setenv(ENV, "1")
    seen = record_requests(monkeypatch)
    with sdk.create_product_session(
        workspace=workspace, provider=profile(tmp_path, Wire()), tools=tools
    ) as session:
        session.submit("compare me")
    [actual] = seen
    assert "Project rule: be brief." in expected.system_prompt
    assert actual.system_prompt == expected.system_prompt
    assert actual.cwd == expected.cwd
    assert (actual.provider_name, actual.model_id) == (
        expected.provider_name,
        expected.model_id,
    )
    # DE44i: the built-in tools with the ordinary model declarations (the
    # durable request holds its schemas frozen).
    from pipy_harness.native.agent.system_messages import tool_declaration

    assert [tool_declaration(t) for t in actual.available_tools] == [
        tool_declaration(t) for t in expected.available_tools
    ]
    assert len(actual.available_tools) == (0 if tools == {} else 7)
    assert texts(actual.messages) == texts(expected.messages) == ["compare me"]


def test_load_context_files_false_leaves_workspace_instructions_out(
    tmp_path, workspace, monkeypatch
):
    (workspace / "AGENTS.md").write_text("Project rule: be brief.\n")
    monkeypatch.setenv(ENV, "1")
    seen = record_requests(monkeypatch)
    with sdk.create_product_session(
        workspace=workspace,
        provider=profile(tmp_path, Wire()),
        tools={},
        load_context_files=False,
    ) as session:
        session.submit("hello")
    assert seen and "Project rule" not in seen[0].system_prompt


# -- existing durable stores (SQLite) ------------------------------------------------


def _store(tmp_path, workspace, wire, *texts_in):
    path = workspace / "product.sqlite"
    with sdk.create_durable_sync_session(
        path, workspace=workspace, profile=profile(tmp_path, wire), tools={}
    ) as session:
        for text in texts_in:
            session.submit(text)
            session.resume()
    return path


@pytest.mark.parametrize("value", [None, "0", "1"])
def test_an_existing_store_opens_durably_under_every_policy(
    tmp_path, workspace, monkeypatch, value
):
    if value is None:
        monkeypatch.delenv(ENV)
    else:
        monkeypatch.setenv(ENV, value)
    wire = Wire()
    path = _store(tmp_path, workspace, wire, "first")
    with sdk.open_product_session(
        workspace=workspace,
        session_path=path,
        provider=profile(tmp_path, wire),
        tools={},
    ) as session:
        assert is_durable(session)
        assert texts(session.snapshot().messages) == ["first", "done"]
        result = session.submit("second")
        assert texts(result.messages) == ["first", "done", "second", "done"]
    # The lease is released: the explicit SDK owns the store at once and
    # sees both submissions.
    with sdk.open_durable_sync_session(path, workspace=workspace) as reopened:
        completed = reopened.completed()
        assert [m.decode().content.value for m in completed.messages] == [
            "first",
            "done",
            "second",
            "done",
        ]
    assert len(wire.calls) == 2


def test_store_open_keeps_the_strict_exact_contract(tmp_path, workspace, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    wire = Wire()
    path = _store(tmp_path, workspace, wire)
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(ValueError, match="workspace does not match"):
        sdk.open_product_session(
            workspace=other, session_path=path, provider=profile(tmp_path, wire)
        )
    with pytest.raises(sdk.DurableOrdinaryUnsupported) as refused:
        sdk.open_product_session(
            workspace=workspace, session_path=path, provider=Recording()
        )
    assert refused.value.capability == "provider"
    with sdk.open_product_session(
        workspace=workspace,
        session_path=path,
        provider=profile(tmp_path, wire),
        tools={},
    ) as session:
        # One writer: a second open in this process refuses before reading.
        with pytest.raises(ValueError):
            sdk.open_product_session(
                workspace=workspace,
                session_path=path,
                provider=profile(tmp_path, wire),
                tools={},
            )
        assert texts(session.submit("only").messages) == ["only", "done"]
    assert len(wire.calls) == 1


def test_an_error_inside_submit_closes_the_lifetime_and_releases_the_store(
    tmp_path, workspace, monkeypatch
):
    monkeypatch.setenv(ENV, "1")
    wire = Wire()
    path = _store(tmp_path, workspace, wire)

    class Failing:
        def emit(self, event):
            raise RuntimeError("observer failed")

    session = sdk.open_product_session(
        workspace=workspace,
        session_path=path,
        provider=profile(tmp_path, wire),
        tools={},
        observer=Failing(),
    )
    with pytest.raises(RuntimeError, match="observer failed"):
        session.submit("first")
    with pytest.raises(RuntimeError, match="closed"):
        session.submit("again")
    # The committed run is kept; the snapshot is still readable.
    assert texts(session.snapshot().messages) == ["first", "done"]
    with sdk.open_durable_sync_session(path, workspace=workspace) as reopened:
        assert len(reopened.completed().messages) == 2
    assert len(wire.calls) == 1


def test_a_jsonl_tree_opens_with_the_legacy_writer_under_the_durable_policy(
    tmp_path, workspace, monkeypatch
):
    tree = NativeSessionTree.create(workspace, session_dir=tmp_path / "trees")
    with sdk.create_product_session(
        workspace=workspace, provider=Recording(), tree=tree
    ) as session:
        session.submit("legacy")
    assert tree.path is not None
    monkeypatch.setenv(ENV, "1")
    with sdk.open_product_session(
        workspace=workspace, session_path=tree.path, provider=Recording()
    ) as session:
        assert type(session) is sdk.ProductSession
        assert texts(session.submit("more").messages)[-2:] == ["more", "done"]


def test_a_migrated_tree_path_follows_its_route_to_the_store(tmp_path, monkeypatch):
    """An exact path to a migrated native tree opens the store its DE41
    route selects, durably, under the legacy policy too."""
    from test_legacy_activation import staged_and_validated

    from pipy_harness.native.session_migration import activate_staged_session
    from pipy_harness.native.session_routes import SessionMigrated

    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    source, workspace, staged = staged_and_validated(tmp_path)
    activate_staged_session(source, staged.path, workspace=workspace)
    wire = Wire()
    with sdk.open_product_session(
        workspace=workspace,
        session_path=source,
        provider=sdk.DurableProviderProfile(
            SPEC,
            auth_path=tmp_path / "auth.json",
            env={},
            runtime_api_key="fixture-key",
            http_client=wire,
        ),
        tools={},
    ) as session:
        assert is_durable(session)
        result = session.submit("after migration")
        assert texts(result.messages)[-2:] == ["after migration", "done"]
    assert len(wire.calls) == 1
    # The frozen tree keeps refusing its legacy writer.
    with pytest.raises(SessionMigrated):
        NativeSessionTree.open(source)


def test_a_memory_session_holds_no_database(tmp_path, workspace, monkeypatch):
    """Selection reads by name only while this process holds no database; a
    Memory session holds none, so an exact open beside it still works."""
    tree = NativeSessionTree.create(workspace, session_dir=tmp_path / "trees")
    tree.close_writer()
    assert tree.path is not None
    monkeypatch.setenv(ENV, "1")
    with sdk.create_product_session(
        workspace=workspace, provider=profile(tmp_path, Wire()), tools={}
    ) as memory:
        with sdk.open_product_session(
            workspace=workspace, session_path=tree.path, provider=Recording()
        ) as legacy:
            assert type(legacy) is sdk.ProductSession
        assert texts(memory.submit("both").messages) == ["both", "done"]


def test_a_relative_store_path_names_the_file_from_the_process_directory(
    tmp_path, workspace, monkeypatch
):
    wire = Wire()
    in_workspace = _store(tmp_path, workspace, wire, "workspace store")
    here = tmp_path / "here"
    here.mkdir()
    with sdk.create_durable_sync_session(
        here / in_workspace.name,
        workspace=workspace,
        profile=profile(tmp_path, wire),
        tools={},
    ) as session:
        session.submit("process directory store")
        session.resume()
    monkeypatch.chdir(here)
    with sdk.open_product_session(
        workspace=workspace,
        session_path=Path(in_workspace.name),
        provider=profile(tmp_path, wire),
        tools={},
    ) as opened:
        assert texts(opened.snapshot().messages)[0] == "process directory store"


def test_a_home_relative_store_path_expands_before_the_selector(tmp_path, monkeypatch):
    home = tmp_path / "HOME"
    home.mkdir()
    wire = Wire()
    _store(tmp_path, home, wire, "home store")
    with sdk.open_product_session(
        workspace=home,
        session_path=Path("~/product.sqlite"),
        provider=profile(tmp_path, wire),
        tools={},
    ) as opened:
        assert is_durable(opened)
        assert texts(opened.snapshot().messages)[0] == "home store"


def test_a_cancel_during_the_admission_aborts_right_after_it(
    tmp_path, workspace, monkeypatch
):
    monkeypatch.setenv(ENV, "1")
    wire = Wire()
    with sdk.create_product_session(
        workspace=workspace, provider=profile(tmp_path, wire), tools={}
    ) as session:
        admit = session._sync.submit
        requested = []
        request = session._sync.request_abort

        def counted():
            requested.append(True)
            return request()

        def cancelled_first(*args, **kwargs):
            session.cancel()
            session.cancel()
            # Nothing is requested before the admission commits.
            assert session._abort_pending is None
            return admit(*args, **kwargs)

        session._sync.request_abort = counted  # type: ignore[method-assign]
        session._sync.submit = cancelled_first  # type: ignore[method-assign]
        result = session.submit("aborted")
        assert texts(result.messages) == ["aborted"]
        assert result.provider_failure is None and wire.calls == []
        assert requested == [True]


def test_a_cancel_behind_a_recovered_run_withdraws_the_new_input(
    tmp_path, workspace, monkeypatch
):
    wire = Wire()
    path = workspace / "product.sqlite"
    with sdk.create_durable_sync_session(
        path, workspace=workspace, profile=profile(tmp_path, wire), tools={}
    ) as session:
        session.submit("earlier")  # admitted, its run never driven
    with sdk.open_product_session(
        workspace=workspace,
        session_path=path,
        provider=profile(tmp_path, wire),
        tools={},
    ) as opened:
        admit = opened._sync.submit

        def cancelled_first(*args, **kwargs):
            opened.cancel()
            return admit(*args, **kwargs)

        opened._sync.submit = cancelled_first  # type: ignore[method-assign]
        result = opened.submit("withdrawn")
        opened._sync.submit = admit  # type: ignore[method-assign]
        assert result.provider_failure is None and wire.calls == []
        assert "withdrawn" not in texts(result.messages)
        assert texts(opened.submit("next").messages)[-1] == "done"
    [(_, request)] = wire.calls
    sent = [m["content"] for m in request["body"]["messages"]]
    assert "withdrawn" not in sent and sent[-1] == "next"


def test_a_cancel_after_the_admission_commits_before_it_returns_aborts(
    tmp_path, workspace, monkeypatch
):
    monkeypatch.setenv(ENV, "1")
    wire = Wire()
    with sdk.create_product_session(
        workspace=workspace, provider=profile(tmp_path, wire), tools={}
    ) as session:
        admit = session._sync.submit

        def cancelled_after(*args, **kwargs):
            admission = admit(*args, **kwargs)
            session.cancel()
            return admission

        session._sync.submit = cancelled_after  # type: ignore[method-assign]
        result = session.submit("aborted")
        assert texts(result.messages) == ["aborted"]
        assert result.provider_failure is None and wire.calls == []


def test_cancel_after_admission_aborts_before_any_provider_call(
    tmp_path, workspace, monkeypatch
):
    monkeypatch.setenv(ENV, "1")
    wire = Wire()
    with sdk.create_product_session(
        workspace=workspace, provider=profile(tmp_path, wire), tools={}
    ) as session:
        drive = session._sync.resume

        def cancelled_first(*args, **kwargs):
            session.cancel()
            pending = session._abort_pending
            assert pending is not None
            pending.result(10)
            return drive(*args, **kwargs)

        session._sync.resume = cancelled_first  # type: ignore[method-assign]
        result = session.submit("aborted")
        session._sync.resume = drive  # type: ignore[method-assign]
        assert texts(result.messages) == ["aborted"]
        assert result.provider_failure is None and wire.calls == []
        # As in Pi, the aborted input stays in the conversation.
        assert texts(session.submit("next").messages) == ["aborted", "next", "done"]
    assert len(wire.calls) == 1


def test_a_cancel_after_a_failed_run_keeps_its_provider_failure(
    tmp_path, workspace, monkeypatch
):
    monkeypatch.setenv(ENV, "1")
    with sdk.create_product_session(
        workspace=workspace, provider=profile(tmp_path, Wire(failure=True)), tools={}
    ) as session:
        drive = session._sync.resume

        def cancelled_after(*args, **kwargs):
            result = drive(*args, **kwargs)
            session.cancel()
            return result

        session._sync.resume = cancelled_after  # type: ignore[method-assign]
        result = session.submit("fails")
    assert result.provider_failure is not None
    assert result.provider_failure.error_type == "DurableRunFailed"


def test_a_store_bound_with_tools_refuses_before_any_write(
    tmp_path, workspace, monkeypatch
):
    from test_session_selection import bucket_of

    from pipy_harness.native.session_discovery import create_session_store

    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    wire = Wire()
    registry = _registry(tmp_path)
    path = create_session_store(
        bucket_of(workspace.resolve()),
        "tooled",
        workspace=workspace.resolve(),
        profile=profile(tmp_path, wire),
        tools=registry,
    )
    before = tree_bytes(tmp_path)
    with pytest.raises(sdk.DurableOrdinaryUnsupported) as refused:
        sdk.open_product_session(
            workspace=workspace,
            session_path=path,
            provider=profile(tmp_path, wire),
            tools={},
        )
    assert refused.value.capability == "tools"
    # No session write and no activity marker (this store has no
    # outstanding log a close could checkpoint).
    assert tree_bytes(tmp_path) == before
    # The store was released; a granted open writes its activity marker, so
    # the comparison above can see one.
    with sdk.open_durable_sync_session(
        path, workspace=workspace, profile=profile(tmp_path, wire), tools=registry
    ) as session:
        assert session.completed().messages == ()
    assert wire.calls == [] and tree_bytes(tmp_path) != before


def test_an_error_the_observer_raises_propagates_and_closes(
    tmp_path, workspace, monkeypatch
):
    monkeypatch.setenv(ENV, "1")

    class Raising:
        def emit(self, event):
            raise ValueError("observer bug")

    notices = []
    session = sdk.create_product_session(
        workspace=workspace,
        provider=profile(tmp_path, Wire()),
        tools={},
        observer=Raising(),
        diagnostic_sink=notices.append,
    )
    with pytest.raises(ValueError, match="observer bug"):
        session.submit("hello")
    assert notices == []
    with pytest.raises(RuntimeError, match="closed"):
        session.submit("again")


def test_idle_cancel_is_inert_for_a_reopened_store(tmp_path, workspace):
    """An input admitted earlier and not yet run is not aborted by an idle
    ``cancel``; the next submission runs it."""
    wire = Wire()
    path = workspace / "product.sqlite"
    with sdk.create_durable_sync_session(
        path, workspace=workspace, profile=profile(tmp_path, wire), tools={}
    ) as session:
        earlier = session.submit("earlier")
    with sdk.open_product_session(
        workspace=workspace,
        session_path=path,
        provider=profile(tmp_path, wire),
        tools={},
    ) as opened:
        opened.cancel()
        result = opened.submit("later")
        assert texts(result.messages)[0] == "earlier"
        assert texts(result.messages)[-2:] == ["later", "done"]
        assert result.provider_failure is None
    with sdk.open_durable_sync_session(path, workspace=workspace) as reopened:
        status = reopened.submission_status(earlier.submission_id).to_tree()
        assert status["status"] == "done"


def test_a_failed_run_is_the_ordinary_provider_failure(
    tmp_path, workspace, monkeypatch
):
    monkeypatch.setenv(ENV, "1")
    with sdk.create_product_session(
        workspace=workspace, provider=profile(tmp_path, Wire(failure=True)), tools={}
    ) as session:
        result = session.submit("fails")
        assert result.provider_failure is not None
        assert result.provider_failure.error_type == "DurableRunFailed"
        assert "private" not in result.provider_failure.message.value
        assert session.snapshot().provider_failure == result.provider_failure


def _users(request):
    return [m.content.value for m in request.messages if type(m) is AgentUserMessage]


def test_file_references_send_the_ordinary_sdk_requests(
    tmp_path, workspace, monkeypatch
):
    """DE44t: the ordinary SDK's requests for a prompt with an ``@path``
    reference, then a later turn: the excerpt rides its turn's request only
    and the session stores the typed text; a missing file is skipped with the
    ordinary line. Memory, SQLite and reopened SQLite (images:
    test_ordinary_file_references.py)."""
    from pipy_harness.native.file_references import resolve_file_references

    (workspace / "notes.txt").write_text("secret notes\n")
    prompt = "read @notes.txt and @gone.txt"
    ordinary = Recording()
    with sdk.create_product_session(
        workspace=workspace, provider=ordinary, tools={}, load_context_files=False
    ) as session:
        session.submit(prompt)
        session.submit("again")
    first, later = ordinary.requests
    excerpt = first.user_prompt
    assert "secret notes" in excerpt and excerpt.startswith(prompt)
    assert _users(first) == [excerpt]
    assert _users(later) == [prompt, "again"]

    monkeypatch.setenv(ENV, "1")
    seen = record_requests(monkeypatch)
    lines = []
    with sdk.create_product_session(
        workspace=workspace,
        provider=profile(tmp_path, Wire()),
        tools={},
        load_context_files=False,
        diagnostic_sink=lines.append,
    ) as session:
        result = session.submit(prompt)
        session.submit("again")
    assert _users(seen[0]) == [excerpt]
    assert _users(seen[1]) == [prompt, "again"]
    assert texts(result.messages) == [prompt, "done"]
    skipped = resolve_file_references(prompt, workspace_root=workspace).diagnostics()
    assert lines == [f"{line}\n" for line in skipped] and "gone.txt" in lines[0]

    path = workspace / "product.sqlite"
    with sdk.create_durable_sync_session(
        path, workspace=workspace, profile=profile(tmp_path, Wire()), tools={}
    ):
        pass
    for text in (prompt, "again"):
        with sdk.open_product_session(
            workspace=workspace,
            session_path=path,
            provider=profile(tmp_path, Wire()),
            tools={},
        ) as opened:
            opened.submit(text)
    assert _users(seen[2]) == [excerpt]
    assert _users(seen[3]) == [prompt, "again"]


def test_an_observer_on_a_fork_gets_a_notice_instead_of_guessed_events(
    tmp_path, workspace
):
    wire = Wire()
    path = workspace / "product.sqlite"
    with sdk.create_durable_sync_session(
        path, workspace=workspace, profile=profile(tmp_path, wire), tools={}
    ) as session:
        session.submit("first")
        completed = session.resume().completed
        session.fork(completed.messages[-1].entry_id)
    sink, notices = Sink(), []
    with sdk.open_product_session(
        workspace=workspace,
        session_path=path,
        provider=profile(tmp_path, wire),
        tools={},
        observer=sink,
        diagnostic_sink=notices.append,
    ) as opened:
        assert len(notices) == 1 and "event projection" in notices[0]
        assert texts(opened.submit("in the fork").messages)[-2:] == [
            "in the fork",
            "done",
        ]
    assert sink.events == [] and len(notices) == 1


# -- SIGKILL cuts with the ordinary writer, recovered by the explicit SDK --------------


ORDINARY_MAIN = r"""
def main():
    import os
    os.environ['PIPY_DURABLE_DEFAULT']='1'
    from pipy_harness.sdk import create_durable_sync_session,open_product_session
    global armed
    wire.names=()
    create_durable_sync_session(root/'product.sqlite',workspace=root,profile=profile,tools={}).close()
    session=open_product_session(workspace=root,session_path=root/'product.sqlite',provider=profile,tools={})
    assert type(session).__name__!='ProductSession'
    armed=True
    session.submit('input')
    raise AssertionError('required kill barrier absent')
main()
"""
ORDINARY_PROGRAM = PROGRAM.split("async def main():", 1)[0] + ORDINARY_MAIN


def _recovery_profile(root):
    return sdk.DurableProviderProfile(
        SPEC,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=CountedWire(root, ()),
    )


@pytest.mark.parametrize("cut", ["admission", "final"])
def test_ordinary_writer_killed_then_explicit_sdk_recovers_once(tmp_path, cut):
    """SIGKILL the ordinary SDK's durable writer after the admission commit
    or after the run's terminal commit, both before ``submit`` returns. A
    fresh owner reopens with the explicit SDK and finishes the committed run
    with one provider call in all; the ordinary SDK then reopens it without
    a call."""
    with Child(ORDINARY_PROGRAM, str(tmp_path), SUPPORT, cut, home=tmp_path) as child:
        before = child.expect(cut)
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    assert before["counts"]["providers"] == (0 if cut == "admission" else 1)
    with sdk.open_durable_sync_session(
        tmp_path / "product.sqlite",
        workspace=tmp_path,
        profile=_recovery_profile(tmp_path),
        tools={},
    ) as session:
        result = session.resume()
        assert result.status == "terminal"
        assert result.inspection.outcome == "completed"
        assert texts(m.decode() for m in result.completed.messages) == [
            "input",
            "done",
        ]
    finished = counts(tmp_path)
    assert finished["providers"] == 1
    with sdk.open_product_session(
        workspace=tmp_path,
        session_path=tmp_path / "product.sqlite",
        provider=_recovery_profile(tmp_path),
        tools={},
    ) as reopened:
        snapshot = reopened.snapshot()
    assert texts(snapshot.messages) == ["input", "done"]
    assert snapshot.user_turn_count == 1 and counts(tmp_path) == finished
