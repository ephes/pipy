"""DE44b: user-invoked legacy migration and reversal, ``pipy durable migrate``.

The command resolves one native session through the DE44a selector (ID,
unique prefix or tree path in the workspace bucket) and runs the DE41
operations under their own locks. These tests drive the command itself, in
process and in child processes killed at the work order's cuts, and check
the DE44a selection, the seed and the reverse export it leads to. A
migration's destination is always a SQLite file (Memory has no frozen
source to migrate or reverse), so every case here is SQLite.
"""

import asyncio
import hashlib
import json
import os
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from generation_support import Wire
from test_legacy_seed import (
    IDENTITY,
    KILL,
    OPEN,
    ordinary_request,
    profile,
    rich_tree,
    stored,
    tree_with,
)
from test_legacy_staging import FIXTURE

from pipy_harness import durable_cli
from pipy_harness.native.durable.legacy_import import SEED_KIND
from pipy_harness.native.legacy_export import LIVE
from pipy_harness.native.legacy_seed import OPEN_CALL
from pipy_harness.native.resource_loading import RuntimeResourceOptions
from pipy_harness.native.session_discovery import create_session_store
from pipy_harness.native.session_routes import (
    SessionMigrated,
    _route_path,
    read_route,
)
from pipy_harness.native.session_selection import select_session, session_request
from pipy_harness.native.session_tree import (
    NativeSessionTree,
    default_native_session_dir,
    native_sessions_root,
)
from pipy_harness.native.session_tree_commands import delete_native_session
from pipy_harness.native.session_writer_fence import claim_identity
from pipy_harness.sdk import DurableProductError, open_durable_product_session

TESTS = Path(__file__).parent
# Content of the rich tree that must never reach the command's output.
PRIVATE = ("look at it", "reasoning", "dropped answer", "pixel", "compacted")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    monkeypatch.setenv("PIPY_NATIVE_SESSIONS_ROOT", str(tmp_path / "state"))
    monkeypatch.delenv("PIPY_DURABLE_DEFAULT", raising=False)
    # The catalog is not consulted: stage binds the fixture profile.
    monkeypatch.setattr(
        durable_cli, "build_profile", lambda *_a: profile(tmp_path, Wire())
    )


def bucket_of(workspace: Path) -> Path:
    return default_native_session_dir(
        workspace.resolve(), sessions_root=native_sessions_root()
    )


def in_bucket(source: Path, workspace: Path) -> Path:
    """Move a tree into its workspace's native bucket, as pipy places it."""
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True, exist_ok=True)
    target = bucket / source.name
    os.replace(source, target)
    return target


def rich_in_bucket(tmp_path: Path) -> tuple[Path, Path]:
    source, workspace = rich_tree(tmp_path)
    return in_bucket(source, workspace), workspace


def cli(capsys, *args: str) -> tuple[int, str, str]:
    code = durable_cli.durable_main(["migrate", *args])
    out, err = capsys.readouterr()
    return code, out, err


def migrate(capsys, action, ref, workspace, *extra, expect=0) -> dict:
    profile_args = ("--provider", "openai", "--model", "gpt-test", "--no-tools")
    args = [
        action,
        "--session",
        ref,
        "--workspace",
        str(workspace),
        "--format",
        "json",
        *(profile_args if action == "stage" else ()),
        *extra,
    ]
    code, out, err = cli(capsys, *args)
    assert code == expect, err
    for text in PRIVATE:
        assert text not in out and text not in err
    if expect:
        assert out == ""
        return {"error": err}
    assert err == ""
    return json.loads(out)


def selected(workspace: Path, ref: str, *, durable: bool = False):
    return select_session(
        workspace.resolve(), session_request(session=ref), durable=durable
    )


async def first_prompt(path, workspace, binding, wire, prompt):
    async with await open_durable_product_session(
        path,
        workspace=workspace,
        profile=profile(path.parent, wire),
        tools={},
        expected_binding=binding,
    ) as product:
        await product.submit(prompt)
        result = await product.resume()
        assert result.completed is not None


def test_migration_and_reversal_by_prefix_id_and_path(tmp_path, capsys):
    source, workspace = rich_in_bucket(tmp_path)
    frozen = source.read_bytes()
    store = source.with_suffix(".sqlite")
    expected = ordinary_request(tmp_path, source, "next question")

    staged = migrate(capsys, "stage", IDENTITY[:7], workspace)
    assert staged == {
        "format": "pipy-durable-output",
        "version": 1,
        "operation": "migrate-stage",
        "session_id": IDENTITY,
        "selected": "jsonl",
        "generation": None,
        "store": str(store),
    }
    # The stage is no session: the tree is still selected and writable.
    assert selected(workspace, IDENTITY).kind == "jsonl"
    validated = migrate(capsys, "validate", IDENTITY, workspace)
    assert validated["operation"] == "migrate-validate"
    assert validated["entries"] == len(frozen.splitlines()) - 1
    assert validated["selected"] == "jsonl"
    activated = migrate(capsys, "activate", str(source), workspace)
    assert (activated["selected"], activated["generation"]) == ("sqlite", 1)
    assert activated["store"] == str(store)
    assert source.read_bytes() == frozen
    with pytest.raises(SessionMigrated):
        NativeSessionTree.open(source)

    # DE44a selects the store under either policy, bound to its generation;
    # the first prompt seeds the imported history and admits the input in
    # one commit, and sends the ordinary request's messages.
    for durable in (False, True):
        chosen = selected(workspace, IDENTITY, durable=durable)
        assert (chosen.kind, chosen.path, chosen.binding) == (
            "sqlite",
            store,
            (IDENTITY, 1),
        )
    wire = Wire()
    asyncio.run(
        asyncio.wait_for(
            first_prompt(store, workspace, chosen.binding, wire, "next question"), 30
        )
    )
    assert len(wire.calls) == 1
    sent = wire.calls[0][1]["body"]["messages"]
    assert sent[1:] == expected["messages"][1:]
    _, rows = stored(store, workspace)
    assert [row["kind"] for row in rows].count(SEED_KIND) == 1
    assert rows[0]["kind"] == SEED_KIND

    reversed_ = migrate(capsys, "reverse", IDENTITY, workspace)
    assert (reversed_["selected"], reversed_["generation"]) == ("jsonl", 2)
    assert reversed_["store"] == str(store)
    raw = source.read_bytes()
    assert raw.startswith(frozen) and raw != frozen
    route = read_route(IDENTITY)
    assert route is not None and route.sha256 == hashlib.sha256(raw).hexdigest()
    # The frozen original's export is the session again, the store is kept.
    assert selected(workspace, IDENTITY).kind == "jsonl"
    assert store.exists()
    NativeSessionTree.open(source).close_writer()


def test_reverse_before_writes_selects_the_unchanged_original(tmp_path, capsys):
    source, workspace = rich_in_bucket(tmp_path)
    frozen = source.read_bytes()
    for action in ("stage", "validate", "activate"):
        migrate(capsys, action, IDENTITY, workspace)
    reversed_ = migrate(capsys, "reverse", IDENTITY, workspace)
    assert (reversed_["selected"], reversed_["generation"]) == ("jsonl", 2)
    assert source.read_bytes() == frozen
    # The unchanged tree can be activated again from the same stage.
    again = migrate(capsys, "activate", IDENTITY, workspace)
    assert (again["selected"], again["generation"]) == ("sqlite", 3)


def test_every_command_repeats_after_a_lost_acknowledgement(tmp_path, capsys):
    source, workspace = rich_in_bucket(tmp_path)
    migrate(capsys, "stage", IDENTITY, workspace)
    # DE41: a repeated stage refuses; the stage it left is checked instead.
    refused = migrate(capsys, "stage", IDENTITY, workspace, expect=1)
    assert refused["error"] == (
        "Durable migration refused: refused: destination already exists\n"
    )
    for _ in range(2):
        assert migrate(capsys, "validate", IDENTITY, workspace)["selected"] == "jsonl"
    first = migrate(capsys, "activate", IDENTITY, workspace)
    assert migrate(capsys, "activate", IDENTITY, workspace) == first
    # Staging a migrated session refuses with DE41's reason.
    refused = migrate(capsys, "stage", IDENTITY, workspace, expect=1)
    assert "session is already migrated" in refused["error"]
    back = migrate(capsys, "reverse", IDENTITY, workspace)
    retry = migrate(capsys, "reverse", IDENTITY, workspace)
    assert back["generation"] == retry["generation"] == 2
    assert back["selected"] == retry["selected"] == "jsonl"
    # The retry acts on no store; it names none rather than a guess.
    assert back["store"] == str(source.with_suffix(".sqlite"))
    assert retry["store"] is None


def test_text_output_names_identity_kind_generation_and_store(tmp_path, capsys):
    source, workspace = rich_in_bucket(tmp_path)
    code, out, err = cli(
        capsys,
        "stage",
        "--session",
        IDENTITY,
        "--workspace",
        str(workspace),
        "--provider",
        "openai",
        "--model",
        "gpt-test",
        "--no-tools",
    )
    assert (code, err) == (0, "")
    store = source.with_suffix(".sqlite")
    assert out == (
        f"migrate stage: session {IDENTITY} selected jsonl generation - store {store}\n"
    )


def test_explicit_store_and_session_dir(tmp_path, capsys):
    source, workspace = rich_tree(tmp_path)
    sessions = tmp_path / "custom-root"
    bucket = default_native_session_dir(workspace.resolve(), sessions_root=sessions)
    bucket.mkdir(parents=True)
    os.replace(source, bucket / source.name)
    destination = tmp_path / "stores" / "elsewhere.sqlite"
    common = ("--session-dir", str(sessions), "--store", str(destination))
    staged = migrate(capsys, "stage", IDENTITY, workspace, *common)
    assert staged["store"] == str(destination)
    migrate(capsys, "validate", IDENTITY, workspace, *common)
    migrate(capsys, "activate", IDENTITY, workspace, *common)
    # Once routed, the session's own store is found without ``--store``.
    back = migrate(
        capsys, "reverse", IDENTITY, workspace, "--session-dir", str(sessions)
    )
    assert (back["selected"], back["store"]) == ("jsonl", str(destination))
    # A retry acts on no store: the route no longer names the one it left.
    retry = migrate(
        capsys, "reverse", IDENTITY, workspace, "--session-dir", str(sessions)
    )
    assert (retry["generation"], retry["store"]) == (2, None)
    # The default root does not list the custom root's session; its route
    # names the ID, so DE44a refuses rather than reporting no session.
    refused = migrate(capsys, "validate", IDENTITY, workspace, expect=1)
    assert refused["error"] == "Durable migration refused: recovery_required\n"
    missing = migrate(capsys, "validate", "absent", workspace, expect=1)
    assert missing["error"] == "Durable migration refused: not_found\n"


@pytest.mark.parametrize(
    "argv",
    [
        ["stage", "--session", "x", "--workspace", "."],
        ["validate", "--session", "x", "--workspace", ".", "--provider", "p"],
        [
            "activate",
            "--session",
            "x",
            "--workspace",
            ".",
            "--provider",
            "p",
            "--model",
            "m",
        ],
        ["reverse", "--session", "x"],
        ["reverse", "--workspace", "."],
        ["rollback", "--session", "x", "--workspace", "."],
        ["validate", "--session", "", "--workspace", "."],
        ["validate", "--session", "x\0", "--workspace", "."],
    ],
)
def test_invalid_requests_refuse_before_any_effect(tmp_path, capsys, argv):
    code, out, err = cli(capsys, *argv)
    assert (code, out) == (2, "")
    assert err == "Durable command unavailable: invalid_request\n"
    assert not (tmp_path / "locks").exists()


def test_refusals_name_a_fixed_reason(tmp_path, capsys):
    source, workspace = rich_in_bucket(tmp_path)
    missing = migrate(capsys, "stage", "absent", workspace, expect=1)
    assert missing["error"] == "Durable migration refused: not_found\n"
    # A workspace that is not the tree's: its bucket lists no such session,
    # and an exact path is refused by DE41's workspace check.
    other = tmp_path / "other"
    other.mkdir()
    foreign = migrate(capsys, "stage", IDENTITY, other, expect=1)
    assert foreign["error"] == "Durable migration refused: foreign_workspace\n"
    mismatch = migrate(capsys, "stage", str(source), other, expect=1)
    assert mismatch["error"] == "Durable migration refused: foreign_workspace\n"
    # A born-durable session has no frozen source: nothing to migrate or
    # reverse, and it stays reachable with the switch off.
    born = create_session_store(
        bucket_of(workspace),
        "born-session",
        workspace=workspace.resolve(),
        profile=profile(tmp_path, Wire()),
        tools={},
    )
    for action in ("stage", "reverse"):
        refused = migrate(capsys, action, "born-session", workspace, expect=1)
        assert refused["error"] == "Durable migration refused: not_legacy\n"
    chosen = selected(workspace, "born-session", durable=False)
    assert (chosen.kind, chosen.path) == ("sqlite", born)
    # Reverse of a session that was never migrated.
    refused = migrate(capsys, "reverse", IDENTITY, workspace, expect=1)
    assert refused["error"] == (
        "Durable migration refused: refused: session is not migrated\n"
    )


def test_writer_second_migrator_and_stale_picker_are_refused(tmp_path, capsys):
    source, workspace = rich_in_bucket(tmp_path)
    tree = NativeSessionTree.open(source)
    try:
        busy = migrate(capsys, "stage", IDENTITY, workspace, expect=1)
    finally:
        tree.close_writer()
    assert busy["error"].startswith("Durable migration refused: busy: ")
    migrate(capsys, "stage", IDENTITY, workspace)
    with claim_identity(IDENTITY, exclusive=True):
        for action in ("validate", "activate"):
            busy = migrate(capsys, action, IDENTITY, workspace, expect=1)
            assert busy["error"].startswith("Durable migration refused: busy: ")
    # A picker listed the tree before activation; its stale choice now
    # follows the route, and its delete is refused.
    picked = select_session(
        workspace.resolve(),
        session_request(session=str(source), expected_id=IDENTITY),
        durable=False,
    )
    assert picked.kind == "jsonl"
    migrate(capsys, "validate", IDENTITY, workspace)
    migrate(capsys, "activate", IDENTITY, workspace)
    again = select_session(
        workspace.resolve(),
        session_request(session=str(source), expected_id=IDENTITY),
        durable=False,
    )
    assert again.kind == "sqlite"
    with pytest.raises(SessionMigrated):
        NativeSessionTree.open(picked.path or source)
    deleted, _ = delete_native_session(source, expected_id=IDENTITY)
    assert not deleted and source.exists()


def test_damaged_route_refuses_recovery_required(tmp_path, capsys):
    source, workspace = rich_in_bucket(tmp_path)
    for action in ("stage", "validate", "activate"):
        migrate(capsys, action, IDENTITY, workspace)
    _route_path(IDENTITY).write_bytes(b"{")
    for action in ("activate", "reverse"):
        refused = migrate(capsys, action, IDENTITY, workspace, expect=1)
        assert refused["error"] == "Durable migration refused: recovery_required\n"
    assert source.exists()


def test_failed_seed_proof_allows_inspection_and_reverse(tmp_path, capsys):
    source, workspace = tree_with(tmp_path, *OPEN)
    source = in_bucket(source, workspace)
    frozen = source.read_bytes()
    for action in ("stage", "validate", "activate"):
        migrate(capsys, action, IDENTITY, workspace)
    store = source.with_suffix(".sqlite")
    chosen = selected(workspace, IDENTITY)

    async def refused():
        async with await open_durable_product_session(
            store,
            workspace=workspace,
            profile=profile(tmp_path, Wire()),
            tools={},
            expected_binding=chosen.binding,
        ) as product:
            with pytest.raises(DurableProductError) as error:
                await product.submit("hello")
            assert error.value.reason == OPEN_CALL

    asyncio.run(asyncio.wait_for(refused(), 15))
    assert durable_cli.durable_main(["inspect", "--store", str(store)]) == 0
    inspected, err = capsys.readouterr()
    assert err == "" and json.loads(inspected)["tasks"] == []
    back = migrate(capsys, "reverse", IDENTITY, workspace)
    assert (back["selected"], back["generation"]) == ("jsonl", 2)
    assert source.read_bytes() == frozen


# -- process death at the work order's cuts ------------------------------------

CHILD = """
import sys, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from generation_support import Wire
from test_legacy_seed import profile
from pipy_harness import durable_cli
import pipy_harness.native.session_migration as migration
import pipy_harness.native.session_routes as routes
cut, tmp, argv = sys.argv[2], Path(sys.argv[3]), sys.argv[4:]
durable_cli.build_profile = lambda *_a: profile(tmp, Wire())
def hold(*args):
    print("ready", flush=True)
    # Racing operations run now; then the parent sends SIGKILL.
    threading.Event().wait(60)
    raise AssertionError("SIGKILL was not delivered")
def after(real):
    def run(*args):
        real(*args)
        hold()
    return run
if cut == "before_stage_publish":
    migration._publish = hold
elif cut == "after_stage_publish":
    migration._publish = after(migration._publish)
elif cut in ("before_route_rename", "before_reverse_route_rename"):
    routes._replace = hold
elif cut == "after_route_rename":
    routes._replace = after(routes._replace)
elif cut == "after_export_rename":
    migration._install_tree = after(migration._install_tree)
sys.exit(durable_cli.durable_main(["migrate", *argv]))
"""


def args_of(action: str, workspace: Path) -> list[str]:
    extra = ["--provider", "openai", "--model", "gpt-test", "--no-tools"]
    return [
        action,
        "--session",
        IDENTITY,
        "--workspace",
        str(workspace),
        "--format",
        "json",
        *(extra if action == "stage" else []),
    ]


def killed_at(tmp_path: Path, cut: str, action: str, workspace: Path, racing):
    child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            CHILD,
            str(TESTS),
            cut,
            str(tmp_path),
            *args_of(action, workspace),
        ],
        stdout=subprocess.PIPE,
        text=True,
        env=os.environ,
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline() == "ready\n"
        racing()
    finally:
        child.send_signal(signal.SIGKILL)
        child.wait(timeout=30)
    assert child.returncode == -signal.SIGKILL


def raced(source: Path, workspace: Path, capsys):
    """While the command holds the exclusive fence: an open writer, a second
    migrator and a picker's delete are all refused."""

    def run():
        from pipy_harness.native.session_writer_fence import LegacyWriterBusy

        with pytest.raises((LegacyWriterBusy, SessionMigrated)):
            NativeSessionTree.open(source)
        second = migrate(capsys, "validate", IDENTITY, workspace, expect=1)
        assert second["error"].startswith("Durable migration refused: ")
        deleted, _ = delete_native_session(source, expected_id=IDENTITY)
        assert not deleted and source.exists()

    return run


@pytest.mark.parametrize("cut", ["before_stage_publish", "after_stage_publish"])
def test_process_death_at_stage_publish(tmp_path, capsys, cut):
    source, workspace = rich_in_bucket(tmp_path)
    store = source.with_suffix(".sqlite")
    killed_at(tmp_path, cut, "stage", workspace, raced(source, workspace, capsys))
    if cut == "before_stage_publish":
        assert not store.exists()
        migrate(capsys, "stage", IDENTITY, workspace)
    else:
        # The complete stage is there; a repeat refuses and validation
        # checks it.
        refused = migrate(capsys, "stage", IDENTITY, workspace, expect=1)
        assert "destination already exists" in refused["error"]
    assert migrate(capsys, "validate", IDENTITY, workspace)["selected"] == "jsonl"
    assert read_route(IDENTITY) is None
    NativeSessionTree.open(source).close_writer()


@pytest.mark.parametrize("cut", ["before_route_rename", "after_route_rename"])
def test_process_death_on_both_sides_of_the_route_rename(tmp_path, capsys, cut):
    source, workspace = rich_in_bucket(tmp_path)
    for action in ("stage", "validate"):
        migrate(capsys, action, IDENTITY, workspace)
    killed_at(tmp_path, cut, "activate", workspace, raced(source, workspace, capsys))
    route = read_route(IDENTITY)
    if cut == "before_route_rename":
        assert route is None
        assert selected(workspace, IDENTITY).kind == "jsonl"
    else:
        assert route is not None and route.generation == 1
        assert selected(workspace, IDENTITY).kind == "sqlite"
    # The repeated command ends with the one generation-1 binding.
    activated = migrate(capsys, "activate", IDENTITY, workspace)
    assert (activated["selected"], activated["generation"]) == ("sqlite", 1)


@pytest.mark.parametrize("cut", ["before", "after"])
def test_process_death_on_both_sides_of_the_first_admission(tmp_path, capsys, cut):
    source, workspace = rich_in_bucket(tmp_path)
    frozen = source.read_bytes()
    for action in ("stage", "validate", "activate"):
        migrate(capsys, action, IDENTITY, workspace)
    chosen = selected(workspace, IDENTITY)
    assert chosen.path is not None
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            KILL,
            str(TESTS),
            str(chosen.path),
            str(workspace),
            cut,
        ],
        timeout=30,
        env=os.environ,
        check=False,
    )
    assert result.returncode == -signal.SIGKILL
    with closing(sqlite3.connect(chosen.path)) as db:
        # The seed and the input commit together or not at all.
        assert db.execute("SELECT count(*) FROM entries").fetchone() == (
            2 * int(cut == "after"),
        )
    if cut == "before":
        # Nothing was written: reverse selects the verified original.
        back = migrate(capsys, "reverse", IDENTITY, workspace)
        assert (back["selected"], back["generation"]) == ("jsonl", 2)
        assert source.read_bytes() == frozen
    else:
        # Live work keeps SQLite selected; the store is kept.
        refused = migrate(capsys, "reverse", IDENTITY, workspace, expect=1)
        assert LIVE in refused["error"]
        assert selected(workspace, IDENTITY).kind == "sqlite"
        assert source.read_bytes() == frozen and chosen.path.exists()


@pytest.mark.parametrize("cut", ["after_export_rename", "before_reverse_route_rename"])
def test_process_death_between_export_rename_and_route_publish(tmp_path, capsys, cut):
    source, workspace = rich_in_bucket(tmp_path)
    frozen = source.read_bytes()
    for action in ("stage", "validate", "activate"):
        migrate(capsys, action, IDENTITY, workspace)
    chosen = selected(workspace, IDENTITY)
    assert chosen.path is not None
    asyncio.run(
        asyncio.wait_for(
            first_prompt(chosen.path, workspace, chosen.binding, Wire(), "one"), 30
        )
    )
    killed_at(tmp_path, cut, "reverse", workspace, raced(source, workspace, capsys))
    # The export may be in place, but the store stays selected.
    exported = source.read_bytes()
    assert exported.startswith(frozen) and exported != frozen
    route = read_route(IDENTITY)
    assert route is not None and route.store == "sqlite"
    assert selected(workspace, IDENTITY).kind == "sqlite"
    back = migrate(capsys, "reverse", IDENTITY, workspace)
    assert (back["selected"], back["generation"]) == ("jsonl", 2)
    assert source.read_bytes() == exported
    assert selected(workspace, IDENTITY).kind == "jsonl"


def test_fixture_tree_has_no_session_bytes_in_output(tmp_path, capsys):
    """The DE41 fixture's records never reach stdout or stderr."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    raw = FIXTURE.read_bytes().replace(
        b'"cwd":"/synthetic"',
        b'"cwd":' + json.dumps(str(workspace.resolve())).encode(),
    )
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True)
    (bucket / "fixture.jsonl").write_bytes(raw)
    outputs = []
    for action in ("stage", "validate", "activate", "reverse"):
        outputs.append(json.dumps(migrate(capsys, action, "de41-fixture", workspace)))
    for text in ("inspect", "other branch", "old cut", "preserve", "iVBORw0"):
        assert all(text not in output for output in outputs)


@pytest.mark.parametrize("no_tools", [False, True])
def test_stage_binds_the_execution_profile(tmp_path, capsys, monkeypatch, no_tools):
    """Stage binds the profile ``pipy durable start`` binds and the tool
    catalog the ordinary routes bind with their default flags (DE44l): the
    built-in tools and the workspace's agent (none with ``--no-tools``);
    the catalog is closed."""
    from pipy_harness import ordinary_catalog

    source, workspace = rich_in_bucket(tmp_path)
    opened = []
    bind = ordinary_catalog.bind_catalog

    class Recorded(ordinary_catalog.OrdinaryCatalog):
        def close(self) -> None:
            opened.append("closed")
            super().close()

    def bind_catalog(workspace, settings, options, resources, suffix, **kwargs):
        opened.append(options.no_tools)
        assert resources == RuntimeResourceOptions()
        assert kwargs["offer_tool_search"] is True
        bound = bind(workspace, settings, options, resources, suffix, **kwargs)
        return Recorded(bound.tools, bound.host, bound.declared)

    monkeypatch.setattr(ordinary_catalog, "bind_catalog", bind_catalog)
    extra = ("--no-tools",) if no_tools else ()
    code, _out, err = cli(
        capsys,
        "stage",
        "--session",
        IDENTITY,
        "--workspace",
        str(workspace),
        "--provider",
        "openai",
        "--model",
        "gpt-test",
        *extra,
    )
    assert (code, err) == (0, "")
    assert opened == [no_tools, "closed"]
    from pipy_harness.native.durable.product_binding import header
    from pipy_harness.native.durable.sqlite import open_sqlite_storage

    store = source.with_suffix(".sqlite")
    storage = open_sqlite_storage(
        str(store), mode="open", schema_policy="validate_current"
    )
    try:
        tools = header(storage, store, workspace.resolve())["tools"]["tools"]
    finally:
        storage.close()
    assert ("read" in tools) is not no_tools


def test_stage_refuses_what_the_ordinary_binding_refuses(tmp_path, capsys):
    """An extension that registers hooks refuses the stage by name before
    any store write (DE44l: the ordinary binding takes only tools)."""
    source, workspace = rich_in_bucket(tmp_path)
    extensions = Path(os.environ["PIPY_CONFIG_HOME"]) / "extensions"
    extensions.mkdir(parents=True)
    (extensions / "hooked.py").write_text(
        "def activate(api):\n    api.on('tool_call', lambda event, ctx: None)\n",
        encoding="utf-8",
    )
    code, out, err = cli(
        capsys,
        "stage",
        "--session",
        IDENTITY,
        "--workspace",
        str(workspace),
        "--provider",
        "openai",
        "--model",
        "gpt-test",
    )
    assert (code, out) == (1, "")
    assert err.startswith("Durable migration refused: unsupported: extension_hooks")
    assert not source.with_suffix(".sqlite").exists()


@pytest.mark.parametrize("sections", [True, False], ids=["sections", "plain"])
def test_stage_with_extension_tools_refuses_imported_system_state(
    tmp_path, capsys, sections
):
    """An agent replaces the prompt sections and tool declarations a
    migrated branch carries, so a stage that would bind extension or MCP
    tools refuses a branch with system messages before any store exists
    (a DE44h blocker); a branch without them stages with the extension."""
    from test_legacy_seed import tree_with

    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import (
        AgentAssistantMessage,
        AgentSystemMessage,
        AgentUserMessage,
    )

    extensions = Path(os.environ["PIPY_CONFIG_HOME"]) / "extensions"
    extensions.mkdir(parents=True)
    (extensions / "greet.py").write_text(
        "from pipy_harness.extensions import ExtensionTool, ToolResult\n"
        "def activate(api):\n"
        "    api.register_tool(ExtensionTool(name='greet', description='Greet',\n"
        "        input_schema={'type': 'object'}, handler=lambda c, a: ToolResult('g')))\n",
        encoding="utf-8",
    )
    system = (AgentSystemMessage(sections=(("policy", "Be careful."),)),)
    source, workspace = tree_with(
        tmp_path,
        *(system if sections else ()),
        AgentUserMessage(ProductContent("hi")),
        AgentAssistantMessage(ProductContent("hello")),
    )
    source = in_bucket(source, workspace)
    code, out, err = cli(
        capsys,
        "stage",
        "--session",
        IDENTITY,
        "--workspace",
        str(workspace),
        "--provider",
        "openai",
        "--model",
        "gpt-test",
    )
    if sections:
        assert (code, out) == (1, "")
        assert err.startswith("Durable migration refused: unsupported: ")
        assert "system" in err
        assert not source.with_suffix(".sqlite").exists()
    else:
        assert (code, err) == (0, "")
        assert source.with_suffix(".sqlite").exists()


def test_stage_resolves_trust_as_the_ordinary_reopen(tmp_path, capsys):
    """A global extension's ``project_trust`` decision binds the stage as it
    binds the ordinary routes: with ``trusted: no`` the project's extension
    is not activated, whatever ``defaultProjectTrust`` says."""
    from test_legacy_seed import tree_with

    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import (
        AgentAssistantMessage,
        AgentUserMessage,
    )

    config = Path(os.environ["PIPY_CONFIG_HOME"])
    (config / "extensions").mkdir(parents=True)
    (config / "settings.json").write_text('{"defaultProjectTrust": "always"}')
    (config / "extensions" / "trust.py").write_text(
        "def activate(api):\n"
        "    @api.on('project_trust')\n"
        "    def trust(event, ctx):\n"
        "        return {'trusted': 'no'}\n",
        encoding="utf-8",
    )
    source, workspace = tree_with(
        tmp_path,
        AgentUserMessage(ProductContent("hi")),
        AgentAssistantMessage(ProductContent("hello")),
    )
    marker = tmp_path / "project-activated"
    project = workspace / ".pipy" / "extensions"
    project.mkdir(parents=True)
    (project / "proj.py").write_text(
        "from pathlib import Path\n"
        "def activate(api):\n"
        f"    Path({str(marker)!r}).write_text('x')\n",
        encoding="utf-8",
    )
    source = in_bucket(source, workspace)
    code, out, err = cli(
        capsys,
        "stage",
        "--session",
        IDENTITY,
        "--workspace",
        str(workspace),
        "--provider",
        "openai",
        "--model",
        "gpt-test",
    )
    assert code == 0, err
    assert not marker.exists()


def test_tree_replaced_after_selection_refuses_under_the_fence(
    tmp_path, capsys, monkeypatch
):
    """The selected identity is checked again by the DE41 call: a tree
    replaced by another session's while the profile is built is not staged."""
    source, workspace = rich_in_bucket(tmp_path)
    other = NativeSessionTree.create(
        workspace, session_dir=tmp_path / "other", session_id="other-session"
    )
    other.append_session_info("other")
    other.close_writer()
    assert other.path is not None

    def swap(*_a):
        os.replace(other.path, source)
        return profile(tmp_path, Wire())

    monkeypatch.setattr(durable_cli, "build_profile", swap)
    refused = migrate(capsys, "stage", IDENTITY, workspace, expect=1)
    assert refused["error"] == (
        "Durable migration refused: refused: native session identity changed\n"
    )
    assert not source.with_suffix(".sqlite").exists()


def test_links_and_paths_outside_the_bucket_are_not_the_session(tmp_path, capsys):
    source, workspace = rich_in_bucket(tmp_path)
    link = tmp_path / "elsewhere.jsonl"
    os.link(source, link)
    # An unmigrated tree is migrated only from its bucket; another hard
    # link elsewhere is not the session, and the stage records the bucket's.
    refused = migrate(capsys, "stage", str(link), workspace, expect=1)
    assert refused["error"] == "Durable migration refused: foreign_workspace\n"
    for action in ("stage", "validate", "activate"):
        migrate(capsys, action, IDENTITY, workspace)
    route = read_route(IDENTITY)
    assert route is not None and route.source == str(source)
    chosen = selected(workspace, IDENTITY)
    assert chosen.path is not None
    asyncio.run(
        asyncio.wait_for(
            first_prompt(chosen.path, workspace, chosen.binding, Wire(), "one"), 30
        )
    )
    frozen = source.read_bytes()
    # A link to the frozen tree names the session: the export replaces the
    # recorded tree, and the route selects it, not the link.
    back = migrate(capsys, "reverse", str(link), workspace)
    assert back["selected"] == "jsonl"
    route = read_route(IDENTITY)
    assert route is not None and route.path == str(source)
    assert source.read_bytes().startswith(frozen) and source.read_bytes() != frozen
    assert link.read_bytes() == frozen
    # A tree of this workspace given by path from another workspace.
    other = tmp_path / "other"
    other.mkdir()
    for action in ("stage", "activate", "reverse"):
        refused = migrate(capsys, action, str(source), other, expect=1)
        assert refused["error"] == "Durable migration refused: foreign_workspace\n"
    assert read_route(IDENTITY) == route


def test_symlink_in_the_bucket_to_a_tree_elsewhere_is_refused(tmp_path, capsys):
    source, workspace = rich_tree(tmp_path)
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True)
    alias = bucket / source.name
    alias.symlink_to(source)
    for ref in (IDENTITY, str(alias)):
        refused = migrate(capsys, "stage", ref, workspace, expect=1)
        assert refused["error"] == "Durable migration refused: foreign_workspace\n"
    assert read_route(IDENTITY) is None
    assert not alias.with_suffix(".sqlite").exists()


def test_store_path_through_a_directory_alias_is_not_the_session(tmp_path, capsys):
    source, workspace = rich_in_bucket(tmp_path)
    destination = tmp_path / "stores" / "elsewhere.sqlite"
    for action in ("stage", "validate", "activate"):
        migrate(capsys, action, IDENTITY, workspace, "--store", str(destination))
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path / "stores")
    for ref in (str(destination), str(alias / destination.name)):
        refused = migrate(capsys, "reverse", ref, workspace, expect=1)
        assert refused["error"] == "Durable migration refused: invalid\n"
    route = read_route(IDENTITY)
    assert route is not None and (route.store, route.generation) == ("sqlite", 1)


@pytest.mark.parametrize("action", ["activate", "reverse"])
def test_repeat_refuses_a_tree_replaced_before_the_fence(
    tmp_path, capsys, monkeypatch, action
):
    """A repeated activation or reverse reads no snapshot; it still checks,
    under the fence, that the tree at the recorded path is this session."""
    import pipy_harness.native.session_migration as migration

    source, workspace = rich_in_bucket(tmp_path)
    for step in ("stage", "validate", "activate"):
        migrate(capsys, step, IDENTITY, workspace)
    if action == "reverse":
        migrate(capsys, "reverse", IDENTITY, workspace)
    route = read_route(IDENTITY)
    other = NativeSessionTree.create(
        workspace, session_dir=tmp_path / "other", session_id="other-session"
    )
    other.close_writer()
    assert other.path is not None
    real = migration.claim_identity

    def swapped(identity, **kwargs):
        os.replace(other.path, source)
        return real(identity, **kwargs)

    monkeypatch.setattr(migration, "claim_identity", swapped)
    refused = migrate(capsys, action, IDENTITY, workspace, expect=1)
    assert refused["error"] == (
        "Durable migration refused: refused: native session identity changed\n"
    )
    assert read_route(IDENTITY) == route


def test_strict_refusal_quotes_nothing_from_the_tree(tmp_path, capsys):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    bucket = bucket_of(workspace)
    bucket.mkdir(parents=True)
    tree = bucket / "malformed.jsonl"
    header = {
        "type": "session",
        "version": 1,
        "id": "SENTINEL id",
        "cwd": str(workspace.resolve()),
        "timestamp": "2026-01-01T00:00:00Z",
    }
    tree.write_text(json.dumps(header) + "\n")
    code, out, err = cli(
        capsys,
        "stage",
        "--session",
        str(tree),
        "--workspace",
        str(workspace),
        "--provider",
        "openai",
        "--model",
        "gpt-test",
        "--no-tools",
    )
    assert (code, out) == (1, "")
    assert "SENTINEL" not in err
    assert err.startswith("Durable migration refused: ")


def test_parent_help_lists_migrate(capsys):
    assert durable_cli.durable_main(["--help"]) == 0
    assert "migrate" in capsys.readouterr().out


def test_stage_of_a_moved_tree_is_not_activated_from_its_new_bucket(tmp_path, capsys):
    """A stage records its tree's path; after the tree moved to another
    bucket (a link left behind), activation from the new bucket refuses,
    so no route names a source outside the bucket it is found in."""
    source, workspace = rich_tree(tmp_path)
    store = tmp_path / "stores" / "moved.sqlite"
    first, second = tmp_path / "root-a", tmp_path / "root-b"
    buckets = [
        default_native_session_dir(workspace.resolve(), sessions_root=root)
        for root in (first, second)
    ]
    for bucket in buckets:
        bucket.mkdir(parents=True)
    old = buckets[0] / source.name
    os.replace(source, old)
    common = ("--store", str(store))
    migrate(capsys, "stage", IDENTITY, workspace, "--session-dir", str(first), *common)
    new = buckets[1] / source.name
    os.replace(old, new)
    old.symlink_to(new)
    for action in ("validate", "activate"):
        refused = migrate(
            capsys,
            action,
            IDENTITY,
            workspace,
            "--session-dir",
            str(second),
            *common,
            expect=1,
        )
        assert refused["error"] == (
            "Durable migration refused: refused: destination stages another source\n"
        )
    assert read_route(IDENTITY) is None


def test_reverse_repeats_beside_a_hard_link_of_the_frozen_tree(tmp_path, capsys):
    source, workspace = rich_in_bucket(tmp_path)
    for action in ("stage", "validate", "activate"):
        migrate(capsys, action, IDENTITY, workspace)
    os.link(source, tmp_path / "backup.jsonl")
    back = migrate(capsys, "reverse", IDENTITY, workspace)
    retry = migrate(capsys, "reverse", IDENTITY, workspace)
    assert back["generation"] == retry["generation"] == 2
    assert retry["selected"] == "jsonl"


def test_bucket_entry_swapped_for_a_link_after_lookup_is_refused(
    tmp_path, capsys, monkeypatch
):
    """The command's resolved path must still be the file's own path under
    the fence: an entry replaced by a symbolic link since the lookup refuses."""
    import pipy_harness.native.session_migration as migration

    source, workspace = rich_in_bucket(tmp_path)
    for action in ("stage", "validate"):
        migrate(capsys, action, IDENTITY, workspace)
    outside = tmp_path / "outside.jsonl"
    real = migration.claim_identity

    def swapped(identity, **kwargs):
        os.replace(source, outside)
        source.symlink_to(outside)
        return real(identity, **kwargs)

    monkeypatch.setattr(migration, "claim_identity", swapped)
    refused = migrate(capsys, "activate", IDENTITY, workspace, expect=1)
    assert refused["error"] == (
        "Durable migration refused: refused: "
        "native session path is not the selected tree\n"
    )
    assert read_route(IDENTITY) is None


def test_repeated_activation_needs_the_recorded_tree_itself(tmp_path, capsys):
    source, workspace = rich_in_bucket(tmp_path)
    for action in ("stage", "validate", "activate"):
        migrate(capsys, action, IDENTITY, workspace)
    route = read_route(IDENTITY)
    renamed = source.with_name("renamed.jsonl")
    os.replace(source, renamed)
    source.symlink_to(renamed)
    for action in ("validate", "activate"):
        refused = migrate(capsys, action, IDENTITY, workspace, expect=1)
        assert refused["error"] == (
            "Durable migration refused: refused: destination stages another source\n"
        )
    assert read_route(IDENTITY) == route


@pytest.mark.parametrize("action", ["validate", "activate"])
def test_link_seen_only_when_the_call_resolves_the_path_is_refused(
    tmp_path, capsys, monkeypatch, action
):
    """The operation uses the path it checked: an entry that was a link to
    an outside copy when the call resolved it, and is restored before the
    fence, still refuses."""
    import shutil

    import pipy_harness.native.session_migration as migration

    source, workspace = rich_in_bucket(tmp_path)
    for step in ("stage", "validate"):
        migrate(capsys, step, IDENTITY, workspace)
    copy = tmp_path / "copy.jsonl"
    shutil.copyfile(source, copy)
    parked = tmp_path / "parked.jsonl"
    real = migration._source_path
    calls = []

    def flicker(path):
        if calls:
            return real(path)
        calls.append(path)
        os.replace(source, parked)
        source.symlink_to(copy)
        try:
            return real(path)
        finally:
            source.unlink()
            os.replace(parked, source)

    monkeypatch.setattr(migration, "_source_path", flicker)
    refused = migrate(capsys, action, IDENTITY, workspace, expect=1)
    assert refused["error"] == (
        "Durable migration refused: refused: "
        "native session path is not the selected tree\n"
    )
    assert read_route(IDENTITY) is None


@pytest.mark.parametrize("operation", ["validate", "activate"])
def test_exact_source_refuses_a_link_before_reading_through_it(tmp_path, operation):
    """With ``exact_source`` a link at the given path refuses before the
    file it points to is read (its identity is never consulted)."""
    from pipy_harness.native.session_migration import (
        LegacyMigrationError,
        activate_staged_session,
        validate_staged_session,
    )

    source, workspace = rich_in_bucket(tmp_path)
    other = NativeSessionTree.create(
        workspace, session_dir=tmp_path / "other", session_id="other-session"
    )
    other.close_writer()
    assert other.path is not None
    link = source.with_name("link.jsonl")
    link.symlink_to(other.path)
    call = {"validate": validate_staged_session, "activate": activate_staged_session}
    with pytest.raises(LegacyMigrationError, match="not the selected tree"):
        call[operation](
            link,
            source.with_suffix(".sqlite"),
            workspace=workspace,
            expected_identity=IDENTITY,
            exact_source=True,
        )
