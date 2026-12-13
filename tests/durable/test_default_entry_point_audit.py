"""DE45e: the ordinary entry points under the released default (P41, P42).

Audit evidence on the DE44 adoption rehearsal's driver
(``test_adoption_rehearsal``): every mode runs in a child process with a
fresh environment in which ``PIPY_DURABLE_DEFAULT`` is absent, with a
private HOME, config, sessions root and lock directory, the configured
extension (``greet``) and MCP server (``srv``) and the recording fixture
wire. Each prompt that offers tools first runs one built-in, one extension
and one MCP tool call; a held prompt is held at the request after them.

- The cross-cutting SIGKILL table: each ordinary entry point (the editor in
  a PTY, the line-mode REPL, ``-p``, ``--mode json``, ``--mode rpc`` and the
  ordinary SDK) is killed with a request in flight while a second start
  refuses ``busy``; the next writer (``-p -c``) resumes the cut run exactly
  once (one resend of the cut request, no second tool effect), and a
  completed reopen by ``--session`` sends nothing and reads every prompt
  and answer once.
- ``--no-session`` on every entry point runs on Memory: answered once, no
  store and no session file anywhere.
- Rollback: under ``0`` a new session is a JSONL tree on the legacy
  executor while an existing store still opens durably; with the variable
  absent again the JSONL latest asks for a choice before any write.
- Output against the legacy route: ``-p`` and ``--mode json`` over the same
  wire print the same answer and exit status and send the same provider
  requests under the default as under ``0``.

Linux and macOS only (POSIX PTY).
"""

from __future__ import annotations

import json
import os
import signal
import sys
from pathlib import Path

import pytest
import test_adoption_rehearsal as rehearsal_driver
from test_adoption_rehearsal import (
    RPC_TOOLS,
    SENTINEL,
    Mode,
    assert_private,
    branch_texts,
    bucket,
    calls,
    configure,
    extension_calls,
    final_rpc,
    json_runs,
    rehearsal,  # noqa: F401 - the driver's fixture
    requests,
    rpc_texts,
    run,
    stores,
    tool_results,
    tui,
    viewer_texts,
)

pytestmark = pytest.mark.skipif(
    sys.platform.startswith("win"), reason="POSIX PTY acceptance"
)

# The released default: the rehearsal fixture with the variable absent.
ABSENT = pytest.mark.parametrize("rehearsal", [None], ids=["absent"], indirect=True)
PLAIN = ["--input-runtime", "plain"]
BUSY = (1, "", "pipy: durable session unavailable: busy\n")
LEGACY_PROFILE = [
    "--native-provider",
    "openai",
    "--native-model",
    "gpt-test",
    "--api-key",
    "fixture-key",
]
# The fixture wire speaks chat completions (the durable profile's
# ``SPEC``); the legacy executor resolves the same model from the catalog.
MODELS = {
    "providers": {
        "openai": {
            "api": "openai-completions",
            "baseUrl": "https://wire.invalid/fixture",
            "models": [{"id": "gpt-test", "name": "Test"}],
        }
    }
}


def legacy_catalog(root: Path) -> None:
    (root / "config" / "models.json").write_text(json.dumps(MODELS))


# Two arms the rehearsal driver lacks: the ordinary SDK's new session
# (``create_product_session``: Memory under the durable policy, with no
# built-in tools)
# and the fixture wire as the legacy executor's transport, so ``0`` runs
# the ordinary executor against the same recorded wire.
ANCHOR = 'if argv and argv[0] == "sdk":'
EXTRA = r"""
from pipy_harness.native import provider_construction as _construction
_catalog = _construction._build_catalog_provider
def _wired(resolved, *, http_client, environment):
    return _catalog(resolved, http_client=http_client or Marked(),
        environment=environment)
_construction._build_catalog_provider = _wired
if argv and argv[0] == "sdk-new":
    from pipy_harness.sdk import create_product_session
    with create_product_session(workspace=workspace, provider=profile,
            tools={}) as session:
        assert type(session).__name__ == "DurableBackedProductSession"
        for prompt in argv[1:]:
            assert session.submit(prompt).provider_failure is None
        say("snapshot", turns=session.snapshot().user_turn_count)
    raise SystemExit(0)
"""


@pytest.fixture(autouse=True)
def audit_program(monkeypatch):
    program = rehearsal_driver.PROGRAM
    assert program.count(ANCHOR) == 1
    monkeypatch.setattr(
        rehearsal_driver, "PROGRAM", program.replace(ANCHOR, EXTRA + ANCHOR)
    )


def no_session_files(root: Path) -> bool:
    state = root / "state"
    return stores(root) == [] and not list(state.rglob("*.jsonl"))


def await_inflight(mode: Mode, word: str) -> None:
    assert mode.event()["event"] == "launch"
    event = mode.event()
    assert (event["event"], event["word"]) == ("inflight", word)


# -- the cross-cutting SIGKILL table ---------------------------------------------

ENTRY_POINTS = ["editor", "line", "print", "json", "rpc", "sdk"]


def killed_with_k_in_flight(root: Path, workspace: Path, entry: str) -> list[str]:
    """``entry`` holds prompt K at its answer request; a competing start
    refuses ``busy``; then SIGKILL. Returns the stderr streams seen."""
    if entry == "editor":
        child = tui(root, workspace, [], PIPY_TEST_HOLD="K")
        try:
            assert child.event()["event"] == "launch"
            child.ready_after(b"(new store)")
            child.type(f"prompt {SENTINEL} K\r")
            assert child.event()["word"] == "K"
            assert run(root, workspace, ["-p", "-c", "prompt X"]) == BUSY
            os.kill(child.process.pid, signal.SIGKILL)
            assert child.process.wait(timeout=30) == -signal.SIGKILL
        finally:
            child.close()
        return []
    hold = {"PIPY_TEST_HOLD": "K"}
    prompt = f"prompt {SENTINEL} K"
    if entry == "sdk":
        # The ordinary SDK opens an existing store exactly (a new SDK
        # session is Memory, below); print creates it with A.
        code, out, err = run(root, workspace, ["-p", "prompt A"])
        assert (code, out) == (0, "answer-for A\n"), err
        (store,) = stores(root)
        mode = Mode(root, workspace, ["sdk", str(store), prompt], **hold)
    elif entry == "line":
        mode = Mode(root, workspace, PLAIN, stdin=prompt + "\n", **hold)
    elif entry == "print":
        mode = Mode(root, workspace, ["-p", prompt], **hold)
    elif entry == "json":
        mode = Mode(root, workspace, ["--mode", "json", prompt], **hold)
    else:
        mode = Mode(root, workspace, RPC_TOOLS, **hold)
    try:
        if entry == "rpc":
            assert mode.event()["event"] == "launch"
            started = mode.ask({"id": "K", "type": "prompt", "message": prompt})
            assert started["data"] == {"disposition": "started"}
            assert mode.event()["word"] == "K"
        else:
            await_inflight(mode, "K")
        # Single writer: a second start refuses before any admission.
        assert run(root, workspace, ["-p", "-c", "prompt X"]) == BUSY
        mode.kill()
        assert mode.process.stderr is not None
        err = mode.process.stderr.read().decode()
        # The line-mode renderer shows the prompt on stderr (its display, as
        # in the ordinary REPL), not a diagnostic.
        return [] if entry == "line" else [err]
    finally:
        mode.close()


@ABSENT
@pytest.mark.parametrize("entry", ENTRY_POINTS)
def test_each_entry_point_killed_mid_run_resumes_once_on_the_next_writer(
    rehearsal,  # noqa: F811 - the imported fixture
    entry,
):
    root, workspace = rehearsal
    assert "PIPY_DURABLE_DEFAULT" not in rehearsal_driver.environment(root, "on")
    diagnostics = killed_with_k_in_flight(root, workspace, entry)
    (store,) = stores(root)
    assert store.parent == bucket(root, workspace)
    sid = store.stem.split("_", 1)[1]
    before = ["A", "A+"] if entry == "sdk" else []
    runs = len(before) // 2
    # K's tool round ran once; its answer request was cut in flight.
    assert requests(root) == [*before, "K", "K+"]
    assert extension_calls(root) == calls(runs + 1)

    # The next writer resumes K's run once (one resend of the cut request,
    # no second tool effect), then answers N.
    code, out, err = run(root, workspace, ["-p", "-c", "prompt N"])
    assert (code, out) == (0, "answer-for N\n"), err
    diagnostics.append(err)
    assert requests(root) == [*before, "K", "K+", "K+", "N", "N+"]
    assert extension_calls(root) == calls(runs + 2)

    # A completed reopen by ``--session`` sends nothing (``final_rpc``
    # asserts it) and every mode reads each prompt and answer once.
    _, messages, stats = final_rpc(root, workspace, sid, RPC_TOOLS)
    expected = [f"prompt {SENTINEL} K", "answer-for K", "prompt N", "answer-for N"]
    if entry == "sdk":
        expected = ["prompt A", "answer-for A", *expected]
    assert rpc_texts(messages) == expected == viewer_texts(store, workspace)
    assert len(tool_results(messages)) == 3 * (runs + 2)
    assert stats["userMessages"] == runs + 2
    assert requests(root)[-1] == "N+"
    assert stores(root) == [store] and not list(root.rglob("*.jsonl"))
    assert_private(root, store, *diagnostics)


# -- --no-session: Memory on every entry point -----------------------------------


@ABSENT
@pytest.mark.parametrize("entry", ENTRY_POINTS)
def test_no_session_runs_on_memory_on_every_entry_point(
    rehearsal,  # noqa: F811 - the imported fixture
    entry,
):
    root, workspace = rehearsal
    flag = ["--no-session"]
    tool_round = ["K", "K+"]
    if entry == "editor":
        child = tui(root, workspace, flag)
        try:
            assert child.event()["event"] == "launch"
            ready = child.ready_after(b"Durable session")
            child.type("prompt K\r")
            child.ready_after(b"answer-for K", after=ready)
            child.type("\x04")
            assert child.exited() == 0
        finally:
            child.close()
    elif entry == "rpc":
        mode = Mode(root, workspace, [*RPC_TOOLS, *flag])
        try:
            assert mode.event()["event"] == "launch"
            started = mode.ask({"id": "K", "type": "prompt", "message": "prompt K"})
            assert started["data"] == {"disposition": "started"}
            mode.record(lambda r: r.get("type") == "agent_end")
            listed = mode.ask({"id": "m", "type": "get_messages"})["data"]["messages"]
            code, _, err = mode.finish()
        finally:
            mode.close()
        assert code == 0, err
        assert rpc_texts(listed) == ["prompt K", "answer-for K"]
    elif entry == "sdk":
        # ``create_product_session``: Memory under the durable policy, with
        # no built-in tools (``tools={}``); the extension's tool still runs.
        mode = Mode(root, workspace, ["sdk-new", "prompt K"])
        try:
            assert mode.event()["event"] == "launch"
            assert mode.event() == {
                "event": "snapshot",
                "pid": mode.process.pid,
                "turns": 1,
            }
            code, _, err = mode.finish()
        finally:
            mode.close()
        assert code == 0, err
    else:
        argv = {
            "line": [*PLAIN, *flag],
            "print": ["-p", *flag, "prompt K"],
            "json": ["--mode", "json", *flag, "prompt K"],
        }[entry]
        stdin = "prompt K\n" if entry == "line" else ""
        code, out, err = run(root, workspace, argv, stdin=stdin)
        assert code == 0, err
        if entry == "json":
            assert json_runs(out) == [["prompt K", "answer-for K"]]
        else:
            assert out.count("answer-for K") == 1, out
    assert requests(root) == tool_round
    assert no_session_files(root)


# -- rollback ---------------------------------------------------------------------


@ABSENT
def test_switch_zero_creates_legacy_trees_and_still_opens_stores_durably(
    rehearsal,  # noqa: F811 - the imported fixture
):
    root, workspace = rehearsal
    legacy_catalog(root)
    # The default creates a store.
    code, out, err = run(root, workspace, ["-p", "prompt A"])
    assert (code, out) == (0, "answer-for A\n"), err
    (store,) = stores(root)
    sid = store.stem.split("_", 1)[1]
    # Under 0 the existing store still opens durably (``-c`` picks it) ...
    code, out, err = run(root, workspace, ["-p", "-c", "prompt B"], policy="0")
    assert (code, out) == (0, "answer-for B\n"), err
    # ... a new session is a JSONL tree on the legacy executor (here over
    # the same fixture wire) and ``-c`` continues it there.
    code, out, err = run(
        root, workspace, ["-p", *LEGACY_PROFILE, "prompt L"], policy="0"
    )
    assert (code, out) == (0, "answer-for L\n"), err
    (tree,) = sorted((root / "state").rglob("*.jsonl"))
    code, out, err = run(
        root, workspace, ["-p", "-c", *LEGACY_PROFILE, "prompt M"], policy="0"
    )
    assert (code, out) == (0, "answer-for M\n"), err
    assert stores(root) == [store]
    assert sorted((root / "state").rglob("*.jsonl")) == [tree]
    assert requests(root) == ["A", "A+", "B", "B+", "L", "L+", "M", "M+"]
    # The legacy tree keeps both turns on its branch.
    assert [t for t in branch_texts(tree) if t.startswith(("prompt", "answer"))] == [
        "prompt L",
        "answer-for L",
        "prompt M",
        "answer-for M",
    ]
    # The variable absent again: the JSONL latest asks for a choice before
    # anything is written or sent ...
    before = tree.read_bytes()
    code, out, err = run(root, workspace, ["-p", "-c", "prompt X"])
    assert code == 2 and "legacy session" in err and out == ""
    assert tree.read_bytes() == before and requests(root)[-1] == "M+"
    # ... and the store reopens exactly.
    _, messages, _ = final_rpc(root, workspace, sid, RPC_TOOLS)
    assert rpc_texts(messages) == [
        "prompt A",
        "answer-for A",
        "prompt B",
        "answer-for B",
    ]
    assert stores(root) == [store]


@ABSENT
def test_a_backup_of_a_closed_store_restores_its_history(
    rehearsal,  # noqa: F811 - the imported fixture
    tmp_path,
):
    """The documented backup: copy a closed store (the database plus any
    ``-wal``); restoring the copy brings back exactly its history, and the
    restored store continues."""
    root, workspace = rehearsal
    code, out, err = run(root, workspace, ["-p", "prompt A"])
    assert (code, out) == (0, "answer-for A\n"), err
    (store,) = stores(root)
    sid = store.stem.split("_", 1)[1]
    backup = tmp_path / "backup"
    backup.mkdir()
    copied = [
        path for path in (store, store.with_name(store.name + "-wal")) if path.exists()
    ]
    for path in copied:
        (backup / path.name).write_bytes(path.read_bytes())
    code, out, err = run(root, workspace, ["-p", "-c", "prompt B"])
    assert (code, out) == (0, "answer-for B\n"), err
    # Restore: the closed store and its sidecars are replaced by the copy.
    for suffix in ("", "-wal", "-shm"):
        store.with_name(store.name + suffix).unlink(missing_ok=True)
    for path in copied:
        path.write_bytes((backup / path.name).read_bytes())
    code, out, err = run(root, workspace, ["-p", "--session", sid, "prompt C"])
    assert (code, out) == (0, "answer-for C\n"), err
    _, messages, _ = final_rpc(root, workspace, sid, RPC_TOOLS)
    assert rpc_texts(messages) == [
        "prompt A",
        "answer-for A",
        "prompt C",
        "answer-for C",
    ]
    assert stores(root) == [store]


# -- output against the legacy route ----------------------------------------------


def fresh_root(root: Path) -> tuple[Path, Path]:
    """Another private root as the rehearsal fixture prepares one."""
    for name in ("home", "config", "state"):
        (root / name).mkdir(parents=True)
    workspace = root / "work"
    workspace.mkdir()
    configure(root)
    return root, workspace


def bodies(root: Path) -> list[list[dict]]:
    """Each provider request's messages whole (roles, system prompt, text,
    tool calls with their IDs and arguments, tool results), the private
    root's path (the system prompt's working directory) as ``<root>``. Both
    roots hold an empty workspace, so the ``ls`` results are equal too."""
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        rows = [b for (b,) in db.execute("SELECT body FROM providers")]
    private = json.dumps(str(root))[1:-1]
    return [json.loads(b.replace(private, "<root>"))["messages"] for b in rows]


def event_shapes(out: str) -> list[str]:
    """Each JSON line's type, with the message role or tool name."""
    shapes = []
    for line in map(json.loads, out.splitlines()):
        shape = line["type"]
        if "message" in line and isinstance(line["message"], dict):
            shape += ":" + line["message"]["role"]
        if "toolName" in line:
            shape += ":" + line["toolName"]
        shapes.append(shape)
    return shapes


@ABSENT
@pytest.mark.parametrize("mode", ["print", "json"])
def test_print_and_json_output_match_the_legacy_route(
    rehearsal,  # noqa: F811 - the imported fixture
    tmp_path,
    mode,
):
    root, workspace = rehearsal
    legacy_root, legacy_workspace = fresh_root(tmp_path / "legacy")
    legacy_catalog(root)
    legacy_catalog(legacy_root)
    argv = ["-p"] if mode == "print" else ["--mode", "json"]
    argv = [*argv, *LEGACY_PROFILE, "prompt K"]
    durable = run(root, workspace, argv)
    legacy = run(legacy_root, legacy_workspace, argv, policy="0")
    assert durable[0] == legacy[0] == 0, (durable[2], legacy[2])
    (store,) = stores(root)
    assert stores(legacy_root) == []
    assert len(list((legacy_root / "state").rglob("*.jsonl"))) == 1
    # The same requests reached the same wire.
    assert bodies(root) == bodies(legacy_root)
    assert requests(root) == requests(legacy_root) == ["K", "K+"]
    if mode == "print":
        assert durable[1] == legacy[1] == "answer-for K\n"
    else:
        assert json_runs(durable[1]) == json_runs(legacy[1])
        # The same event sequence, header first and ``agent_settled`` last.
        # The same event sequence, header first and ``agent_settled`` last,
        # apart from the legacy run's system message (declared: the durable
        # routes emit no system message events, DE44e limit 5).
        system = ["message_start:system", "message_end:system"]
        durable_shapes, legacy_shapes = (
            event_shapes(durable[1]),
            event_shapes(legacy[1]),
        )
        assert [s for s in legacy_shapes if s.endswith(":system")] == system
        assert durable_shapes == [s for s in legacy_shapes if s not in system]
        assert durable_shapes[0] == "session" and durable_shapes[-1] == "agent_settled"
        assert json_runs(durable[1]) == [["prompt K", "answer-for K"]]
