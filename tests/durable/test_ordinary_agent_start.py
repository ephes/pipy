"""DE44zc: ``before_agent_start`` and ``mcp_servers_change`` on the ordinary
durable routes.

``before_agent_start`` hooks run once for each prompt that starts a run,
before its admission, over the template's prompt and its sections, as the
ordinary loop composes a run's prompt (``loop_step._RunSystemPrompt``): a
section a hook sets replaces the prompt's (or follows it), an invalid one
is reported and left out, appended text follows on a line of its own. The
admission stores the result with the run (the run document's ``system``
record, its seed's prompt), so recovery and a reopen send it again without
running the hooks; a run a boundary starts keeps it. ``mcp_servers_change``
runs after ``session_start`` and before each prompt that starts a run, once
per change of the extensions' MCP registrations. Both refuse by name where
the ordinary meaning does not hold (beside the built-in MCP).

The workspace is ``test_ordinary_extension_catalog``'s (a global extension
``greet``, the stdio MCP server ``srv``) with one more global extension,
``start``, that logs what it sees. SQLite evidence comes from a fresh
process SIGKILLed after the admission committed and before its request.
"""

from __future__ import annotations

import asyncio
import json
import signal
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlite_child_support import Child
from test_host_agent import workspace as host_workspace
from test_ordinary_extension_catalog import (
    ENV,
    SUPPORT,
    _auto_codemode,
    profile,
    run,
    session_files,
    stores,
    use_wire,
)
from tool_support import CountedWire

from pipy_harness import sdk

START = r"""
import json
from pathlib import Path
from types import SimpleNamespace
from pipy_harness.extensions import BeforeAgentStartResult
ROOT = Path(__ROOT__)
LOG = ROOT / "start.log"
def log(*entry):
    with LOG.open("a") as out:
        out.write(json.dumps(entry) + "\n")
def runs():
    if not LOG.exists():
        return 0
    return sum(1 for line in LOG.read_text().splitlines() if '"start"' in line)
def on_start(event, ctx):
    count = runs() + 1
    log("start", event.system_prompt)
    sections = event.system_prompt_options.sections
    sections["rules"] = f"- Run {count} rule"
    sections["Bad Name"] = "ignored"
    return BeforeAgentStartResult(append_system_prompt=f"Hooked run {count}.")
def activate(api):
    api.on("before_agent_start", on_start)
"""

SERVERS = r"""
import json
from pathlib import Path
from types import SimpleNamespace
ROOT = Path(__ROOT__)
LOG = ROOT / "servers.log"
def on_change(event, ctx):
    with LOG.open("a") as out:
        out.write(json.dumps(sorted(s.name for s in event.servers)) + "\n")
def activate(api):
    def started(event, ctx):
        api.register_mcp_server("remote", {"url": "https://example.invalid/mcp"})
    def add(ctx, args):
        api.register_mcp_server(args, {"url": "https://example.invalid/mcp"})
    api.on("session_start", started)
    api.on("mcp_servers_change", on_change)
    api.register_command("add", "Register a server", add)
"""


@pytest.fixture
def root(tmp_path, monkeypatch):
    """``test_ordinary_extension_catalog``'s workspace."""
    for name, value in host_workspace(tmp_path).items():
        monkeypatch.setenv(name, value)
    _auto_codemode(tmp_path, False)
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    # DE44h: the legacy reference unless a test sets 1 (absent is durable).
    monkeypatch.setenv(ENV, "0")
    monkeypatch.delenv("PI_SESSION_DIR", raising=False)
    (tmp_path / "work").mkdir()
    return tmp_path


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """``test_ordinary_start``'s isolation: a migrated store's route is
    published in this test's own lock directory."""
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(tmp_path / "sessions"))


def _extension(root: Path, name: str, source: str) -> None:
    (root / "PIPY_CONFIG_HOME" / "extensions" / f"{name}.py").write_text(
        source.replace("__ROOT__", repr(str(root))), encoding="utf-8"
    )


def shown(root: Path) -> list[str]:
    """The base prompt each ``before_agent_start`` call was shown."""
    path = root / "start.log"
    if not path.exists():
        return []
    return [json.loads(line)[1] for line in path.read_text().splitlines()]


def changes(root: Path) -> list[list[str]]:
    path = root / "servers.log"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def system(body: dict) -> str:
    return "".join(
        m["content"] if isinstance(m["content"], str) else json.dumps(m["content"])
        for m in body["messages"]
        if m["role"] in ("system", "developer")
    )


def bodies(wire: CountedWire) -> list[dict]:
    return [call[1]["body"] for call in wire.calls]


def hooked(base: str, run: int) -> str:
    """The ordinary composition of the hook above: its ``rules`` section
    replaces the prompt's where it stands, its text follows."""
    start = base.index("<rules>\n")
    end = base.index("\n</rules>", start) + len("\n</rules>")
    rules = f"<rules>\n- Run {run} rule\n</rules>"
    return base[:start] + rules + base[end:] + f"\nHooked run {run}."


# -- print and JSON: Memory, SQLite and the reopened store ---------------------------


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_the_hooks_shape_the_run_prompt_once_per_run(root, monkeypatch, flags):
    _extension(root, "start", START)
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", *flags, "hello")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    (base,) = shown(root)
    assert "<rules>\n" in base and "Hooked" not in base
    assert system(bodies(wire)[0]) == hooked(base, 1)
    # The ordinary report of an invalid section a hook set.
    assert (
        streams.stderr.splitlines().count(
            "pipy: ignored invalid system prompt section 'Bad Name' set by a "
            "before_agent_start hook"
        )
        == 1
    ), streams.stderr
    if flags:
        assert session_files(root) == []
        return
    # Reopened: the next prompt starts a run of its own, which runs the hooks
    # once more over the same template; the stored run is not asked again.
    code, streams = run(monkeypatch, root, "--mode", "json", "--no-mcp", "-c", "more")
    assert code == 0, streams.stderr
    assert shown(root) == [base, base]
    assert len(wire.calls) == 2
    assert system(bodies(wire)[1]) == hooked(base, 2)


def test_a_prompt_the_input_hooks_handle_runs_no_agent_start(root, monkeypatch):
    _extension(root, "start", START)
    _extension(
        root,
        "drop",
        "from pipy_harness.extensions import InputHandled\n"
        "def activate(api):\n"
        "    api.on('input', lambda event, ctx: InputHandled())\n",
    )
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", "drop")
    assert code == 0, streams.stderr
    assert wire.calls == [] and shown(root) == []


# -- SIGKILL after the admission committed -------------------------------------------


PRINT_PROGRAM = r"""
import os
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,sys.argv[2])
root=Path(sys.argv[1]);cut=sys.argv[3]
for name in ('HOME','PIPY_AUTH_DIR','PIPY_CONFIG_HOME','XDG_STATE_HOME'):
    os.environ[name]=str(root/name)
os.environ['PIPY_NATIVE_WRITER_LOCK_DIR']=str(root/'locks')
os.environ['PIPY_DURABLE_DEFAULT']='1'
from contextlib import redirect_stdout
from generation_support import SPEC
from tool_support import CountedWire,counts
from pipy_harness import cli,ordinary_startup,sdk
from pipy_harness.native.durable import sqlite
event_stream=sys.stdout
def say(event,**fields):
    event_stream.write(json.dumps({'event':event,'pid':os.getpid(),**fields})+'\n');event_stream.flush()
def barrier(stage):
    say(stage,counts=counts(root))
    assert command()=='release'
wire=CountedWire(root,())
profile=sdk.DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
ordinary_startup.startup_profile=lambda *a,**k:profile
def committed(db):
    rows=[sqlite._decode(r[0]) for r in db.execute('SELECT record FROM tasks')]
    # The admission committed the run's generation; no request yet.
    if any(r['kind']=='pi.generation' for r in rows): barrier(cut)
sqlite._after_commit=committed
with (root/'killed-print-output.txt').open('w') as output,redirect_stdout(output):
    cli.main(['-p','--no-mcp','--cwd',str(root/'work'),'input'])
raise AssertionError('required kill barrier absent')
"""


def test_a_kill_after_the_admission_never_runs_the_hooks_again(root, monkeypatch):
    _extension(root, "start", START)
    with Child(PRINT_PROGRAM, str(root), SUPPORT, "admitted", home=root) as child:
        before = child.expect("admitted")
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    assert before["counts"]["providers"] == 0
    (base,) = shown(root)
    (store,) = stores(root)
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "--mode", "json", "--no-mcp", "-c", "after")
    assert code == 0, streams.stderr
    # The recovered run sends the prompt its hooks left before the kill.
    # The new prompt meets the recovered run active: it is queued (no hook
    # runs for it, as for an ordinary prompt during a run) and the run its
    # boundary starts keeps the record.
    recovered, later = bodies(wire)
    assert system(recovered) == hooked(base, 1)
    assert system(later) == hooked(base, 1)
    assert shown(root) == [base]
    # Reopened twice more by independent owners: nothing runs again.
    for _ in range(2):
        with sdk.open_durable_sync_session(store, workspace=root / "work") as session:
            assert session.completed().messages
    assert len(shown(root)) == 1 and len(wire.calls) == 2
    # The next prompt on the idle store starts a run of its own.
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", "-c", "next")
    assert code == 0, streams.stderr
    assert shown(root) == [base, base]
    assert system(bodies(wire)[-1]) == hooked(base, 2)
    assert stores(root) == [store]


# -- a run a boundary starts keeps the record ---------------------------------------


def test_a_boundary_run_keeps_its_prompt_and_the_store_reopens(tmp_path):
    from test_inbox_boundaries import Script
    from test_product_configure import create, reopen

    calls: list[str] = []

    def before_run(prompt: str, mid_convo: bool) -> str:
        assert not mid_convo
        calls.append(prompt)
        return prompt + "\nHooked."

    async def first():
        wire = Script()
        async with await create(tmp_path, wire) as product:
            await product.configure(before_run=before_run)
            await product.submit("first")
            # Queued behind the admitted run: no hook, a successor at its
            # final boundary.
            await product.follow_up("second")
            await product.resume()
        return wire

    wire = asyncio.run(asyncio.wait_for(first(), 60))
    assert len(calls) == 1
    assert len(wire.bodies) == 2
    assert {system(body) for body in wire.bodies} == {calls[0] + "\nHooked."}

    async def reopened():
        wire = Script()
        async with await reopen(tmp_path, wire) as product:
            # The stored runs validate; a new prompt without hooks runs on
            # the template's prompt.
            await product.submit("third")
            await product.resume()
        return wire

    later = asyncio.run(asyncio.wait_for(reopened(), 60))
    assert [system(body) for body in later.bodies] == [calls[0]]


# -- the SDK ------------------------------------------------------------------------


def test_the_sdk_runs_the_hooks_for_each_prompt(root, monkeypatch):
    _extension(root, "start", START)
    monkeypatch.setenv(ENV, "1")
    wire = CountedWire(root, ())
    with sdk.create_product_session(
        workspace=root / "work", provider=profile(root, wire)
    ) as session:
        session.submit("first")
        session.submit("second")
    base = shown(root)[0]
    assert shown(root) == [base, base]
    assert [system(body) for body in bodies(wire)] == [
        hooked(base, 1),
        hooked(base, 2),
    ]


# -- mcp_servers_change ----------------------------------------------------------------


def test_registration_changes_reach_the_handler(root, monkeypatch):
    """The change ``session_start`` made fires before the first prompt's run;
    a command's registration fires before the next prompt's run."""
    _extension(root, "servers", SERVERS)
    monkeypatch.setenv(ENV, "1")
    wire = CountedWire(root, ())
    with sdk.create_product_session(
        workspace=root / "work", provider=profile(root, wire)
    ) as session:
        assert changes(root) == [["remote"]]
        session.submit("first")
        session.submit("/add other")
        assert changes(root) == [["remote"]]
        session.submit("second")
        assert changes(root) == [["remote"], ["other", "remote"]]
    assert len(wire.calls) == 2


def test_print_fires_the_session_start_change(root, monkeypatch):
    _extension(root, "servers", SERVERS)
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", "hello")
    assert code == 0, streams.stderr
    assert changes(root) == [["remote"]] and len(wire.calls) == 1


# -- refusals before any file ----------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "source", "event"),
    [
        ("start", START, "before_agent_start"),
        ("servers", SERVERS, "mcp_servers_change"),
    ],
    ids=["before_agent_start", "mcp_servers_change"],
)
def test_beside_the_builtin_mcp_the_hooks_refuse_by_name(
    root, monkeypatch, name, source, event
):
    _extension(root, name, source)
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "hello")
    assert code == 2, streams.stderr
    assert "extension_hooks is not supported" in streams.stderr
    assert event in streams.stderr and "--no-mcp" in streams.stderr
    assert streams.stdout == "" and session_files(root) == []
    assert wire.calls == [] and shown(root) == []


# -- review round 1 ------------------------------------------------------------------


def test_a_migrated_store_shows_the_hooks_its_configured_prompt(tmp_path, isolated):
    """The start a migrated store stores with its seeding admission is the
    prompt the hooks are shown and the run's record builds on."""
    import test_legacy_seed as legacy
    from generation_support import Wire
    from test_ordinary_start import _migrated

    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import (
        AgentAssistantMessage,
        AgentUserMessage,
    )

    _source, workspace, path = _migrated(
        tmp_path,
        AgentUserMessage(ProductContent("legacy question")),
        AgentAssistantMessage(ProductContent("legacy answer")),
    )
    wire = Wire()
    shown_prompts: list[str] = []

    def before_run(prompt: str, _mid: bool) -> str:
        shown_prompts.append(prompt)
        return prompt + "\nHooked."

    async def first_input():
        async with await sdk.open_durable_product_session(
            path, workspace=workspace, profile=legacy.profile(tmp_path, wire), tools={}
        ) as product:
            await product.configure(
                system_prompt="Seeded preamble.", before_run=before_run
            )
            await product.submit("after")
            await product.resume()

    asyncio.run(asyncio.wait_for(first_input(), 30))
    assert shown_prompts == ["Seeded preamble."]
    assert system(wire.calls[0][1]["body"]) == "Seeded preamble.\nHooked."


def test_a_prompt_configured_after_the_seed_is_the_one_shown(tmp_path, isolated):
    """Once the seeding admission stored the migrated store's start, a
    prompt configured later is the template the next run's hooks see."""
    import test_legacy_seed as legacy
    from generation_support import Wire
    from test_ordinary_start import _migrated

    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import (
        AgentAssistantMessage,
        AgentUserMessage,
    )

    _source, workspace, path = _migrated(
        tmp_path,
        AgentUserMessage(ProductContent("legacy question")),
        AgentAssistantMessage(ProductContent("legacy answer")),
    )
    wire = Wire()
    shown_prompts: list[str] = []

    def before_run(prompt: str, _mid: bool) -> None:
        shown_prompts.append(prompt)

    async def two_inputs():
        async with await sdk.open_durable_product_session(
            path, workspace=workspace, profile=legacy.profile(tmp_path, wire), tools={}
        ) as product:
            await product.configure(
                system_prompt="Seeded preamble.", before_run=before_run
            )
            await product.submit("first")
            await product.resume()
            await product.configure(system_prompt="Changed preamble.")
            await product.submit("second")
            await product.resume()

    asyncio.run(asyncio.wait_for(two_inputs(), 30))
    assert shown_prompts == ["Seeded preamble.", "Changed preamble."]
    assert system(wire.calls[1][1]["body"]) == "Changed preamble."


MID_CONVO = {"supportsMidConvoSystemMessages": True}


def test_a_model_with_mid_conversation_system_messages_refuses(root, monkeypatch):
    """The ordinary request of a hooked run sends its forced prompt and no
    transcript system message; the durable agent's rows would be sent."""
    import dataclasses

    from generation_support import SPEC

    from pipy_harness import ordinary_startup

    _extension(root, "start", START)
    monkeypatch.setenv(ENV, "1")
    wire = CountedWire(root, ())
    mid = sdk.DurableProviderProfile(
        dataclasses.replace(SPEC, compat=MID_CONVO),
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )
    monkeypatch.setattr(ordinary_startup, "startup_profile", lambda *_a, **_k: mid)
    code, streams = run(monkeypatch, root, "-p", "--no-mcp", "hello")
    assert code == 2, streams.stderr
    assert "extension_hooks is not supported" in streams.stderr
    assert "before_agent_start" in streams.stderr
    assert session_files(root) == [] and wire.calls == [] and shown(root) == []


def test_the_admission_tells_the_hooks_the_models_compat(tmp_path):
    """A model change after the start (RPC ``set_model``, the terminal) is
    met at the next admission: the hooks are told before they run."""
    import dataclasses

    from generation_support import SPEC
    from test_inbox_boundaries import Script
    from test_product_configure import create

    seen: list[bool] = []

    def before_run(prompt: str, mid_convo: bool) -> None:
        seen.append(mid_convo)

    async def admit():
        async with await create(
            tmp_path, Script(), dataclasses.replace(SPEC, compat=MID_CONVO)
        ) as product:
            await product.configure(before_run=before_run)
            await product.submit("first")

    asyncio.run(asyncio.wait_for(admit(), 30))
    assert seen == [True]


LATE = r"""
import json
from pathlib import Path
from types import SimpleNamespace
ROOT = Path(__ROOT__)
def on_start(event, ctx):
    API[0].register_mcp_server("late", {"url": "https://example.invalid/mcp"})
def on_change(event, ctx):
    with (ROOT / "servers.log").open("a") as out:
        out.write(json.dumps(sorted(s.name for s in event.servers)) + "\n")
    if not SENT:
        # Once: each prompt's hooks register again, a change each time.
        SENT.append(True)
        API[0].send_user_message("queued by the handler")
API = []
SENT = []
def activate(api):
    API.append(api)
    api.on("before_agent_start", on_start)
    api.on("mcp_servers_change", on_change)
    api.register_command("mcp", "Own MCP", lambda ctx, args: None)
"""


def test_a_registration_by_the_hooks_fires_before_the_run(root, monkeypatch):
    """A server ``before_agent_start`` registers fires before the run's
    request; the handler's queued prompt runs after the run (DE44zg, as
    the ordinary loop runs an extension prompt); an extension that owns
    ``/mcp`` leaves no built-in MCP to refuse beside."""
    _extension(root, "late", LATE)
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(root, monkeypatch, calls=())
    code, streams = run(monkeypatch, root, "-p", "hello")
    assert code == 0, streams.stderr
    # The prompt's own run registers again: one more change, no message.
    assert changes(root) == [["late"], ["late"]] and len(wire.calls) == 2
    last = wire.calls[1][1]["body"]["messages"][-1]
    assert "queued by the handler" in json.dumps(last)
    assert "dropped" not in streams.stderr


# -- RPC: a transition and a model change ---------------------------------------------


def test_a_transition_forgets_the_outgoing_sessions_registrations(root, monkeypatch):
    """As the ordinary runtime the replacement loads again: what the
    outgoing session registered (its change not yet fired) is gone, the
    replacement's ``session_start`` registers again and fires once."""
    from test_ordinary_rpc import Ordinary, ask

    _extension(root, "servers", SERVERS)
    monkeypatch.setenv(ENV, "1")
    use_wire(root, monkeypatch, calls=())
    rpc = Ordinary(root, "--mode", "rpc", "--no-mcp")
    try:
        command = {"id": "a", "type": "prompt", "message": "/add other"}
        assert ask(rpc, command)["success"]
        assert ask(rpc, {"id": "n", "type": "new_session"})["success"]
    finally:
        assert rpc.close() == 0
    assert changes(root) == [["remote"], ["remote"]]


def test_a_model_change_to_mid_conversation_system_messages_refuses(root, monkeypatch):
    """``set_model`` to a model the hooks refuse answers the named refusal
    and changes nothing; the next prompt runs on the bound model."""
    import dataclasses

    from generation_support import SPEC
    from test_ordinary_rpc import Ordinary, ask, ends

    from pipy_harness import ordinary_startup

    _extension(root, "start", START)
    monkeypatch.setenv(ENV, "1")
    wire = CountedWire(root, ())
    mid = sdk.DurableProviderProfile(
        dataclasses.replace(SPEC, model_id="gpt-mid", compat=MID_CONVO),
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )

    def build(args, *_a, **_k):
        return mid if args.native_model == "gpt-mid" else profile(root, wire)

    monkeypatch.setattr(ordinary_startup, "startup_profile", build)
    rpc = Ordinary(root, "--mode", "rpc", "--no-mcp")
    try:
        state = {"id": "s", "type": "get_state"}
        before = ask(rpc, state)["data"]["model"]
        command = {
            "id": "m",
            "type": "set_model",
            "provider": "openai",
            "modelId": "gpt-mid",
        }
        refused = ask(rpc, command)
        assert not refused["success"]
        assert "extension_hooks is not supported" in refused["error"]
        assert "before_agent_start" in refused["error"]
        assert ask(rpc, state)["data"]["model"] == before
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "go"})["success"]
        rpc.until(ends(1))
    finally:
        assert rpc.close() == 0
    assert len(wire.calls) == 1 and len(shown(root)) == 1


def test_a_released_batch_s_cleanup_anomaly_has_one_prefix(monkeypatch, capsys):
    from pipy_harness import ordinary_startup
    from pipy_harness.native.extensions import activation

    skipped = activation._ActivationCleanup(skipped_published=1)
    monkeypatch.setattr(activation, "_dispose_activation_results", lambda _a: skipped)
    ordinary_startup.release(SimpleNamespace(activated=()))
    assert capsys.readouterr().err == f"{skipped.anomaly_diagnostic}\n"
    assert skipped.anomaly_diagnostic.count("pipy: ") == 1
