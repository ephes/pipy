"""DE44g limit 8: the adoption rehearsal against one live provider.

Opt-in: skipped unless ``PIPY_LIVE_PROVIDER`` names the provider (the
supported live path is ``openai-codex``; ``PIPY_LIVE_MODEL`` picks the model,
default ``gpt-6-luna``). The credentials are read where the owner's auth
store keeps them (``PIPY_LIVE_AUTH_DIR``, default
``~/.local/state/pipy/auth``); nothing here logs in, copies or prints them.

The rehearsal's workflows (``test_adoption_rehearsal.py``) run once each
with ``PIPY_DURABLE_DEFAULT=1`` set explicitly, every mode its own process
with a private HOME, config, sessions root and lock directory, and the
ordinary provider construction unchanged: no profile or HTTP client is
injected, so the store binds the real Codex transport. Each child wraps the
real transport calls (``UrllibSseHTTPClient.post_sse`` and
``WebsocketsSyncClient.post_events``) only to count them, content-free, and
for three deterministic points:

- *held*: the answer request after a prompt's tool round receives the whole
  live answer, then the child reports ``inflight`` and blocks until the test
  kills it (the answer was charged but never committed, so resume sends it
  again once, DE17);
- *stalled*: a stream that has delivered its first live event waits until
  the operator's abort cancels the turn (live cancel mid-stream);
- *injected*: the first request of a prompt fails with HTTP 503 before
  anything is sent, so the generation's retry reaches the live provider.

Paths: the fresh store forward (TUI → print → RPC held and killed with a
steer queued, a competing writer and the read-only viewer → JSON under
``0`` → SDK → TUI → RPC cancel and retry → completed reopen), the migrated
legacy session (SDK through the frozen tree's path → RPC killed → JSON →
print → TUI → reverse), RPC clone and fork of a tool-free session, and the
ordinary SDK's ephemeral Memory session. The model's prompts ask for one
``ls`` call and a fixed short answer; live answers vary, so the checks are
structural (counts, keys, usage sums, bindings) and the answer marker is
recorded, not required, where it is not needed to drive a step.

With ``PIPY_LIVE_RECEIPT`` set, a content-free receipt (no prompts,
answers, tokens or account data) is written there; the committed one is
``tests/fixtures/durable/de44g-live-receipt-v1.json``.
"""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import stat
import subprocess
import sys
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
import test_adoption_rehearsal as rehearsal_module
import test_tui_process
from test_adoption_rehearsal import (
    ENV,
    LEGACY,
    SENTINEL,
    Mode,
    assert_live_sidecars,
    assert_private,
    branch_texts,
    bucket,
    json_runs,
    legacy_tree,
    once,
    rpc_texts,
    stores,
    tool_results,
    viewer_keys,
    viewer_rpc,
    viewer_texts,
)
from test_tui_process import PRELUDE, TuiChild, screen_rows

PROVIDER = os.environ.get("PIPY_LIVE_PROVIDER", "")
MODEL = os.environ.get("PIPY_LIVE_MODEL", "gpt-6-luna")
AUTH = Path(
    os.environ.get("PIPY_LIVE_AUTH_DIR")
    or Path.home() / ".local" / "state" / "pipy" / "auth"
)
RECEIPT = os.environ.get("PIPY_LIVE_RECEIPT", "")

pytestmark = [
    pytest.mark.skipif(
        PROVIDER != "openai-codex",
        reason="live provider evidence: set PIPY_LIVE_PROVIDER=openai-codex",
    ),
    pytest.mark.skipif(sys.platform.startswith("win"), reason="POSIX PTY"),
]

PROFILE = ["--native-provider", PROVIDER, "--native-model", MODEL]
TOOLS = ["-ne", *PROFILE]
RPC_TOOLS = ["--mode", "rpc", *PROFILE]
RPC_PLAIN = [*RPC_TOOLS, "--no-tools"]
# Live answers take longer than the fixture wire's.
WAIT = 240.0

LIVE = r"""
import sqlite3, threading, time, urllib.error
from contextlib import closing
from pathlib import Path
from pipy_harness.native import openai_codex_provider as codex
root = Path(sys.argv[1])
hold = os.environ.get("PIPY_TEST_HOLD", "")
stall = os.environ.get("PIPY_TEST_STALL", "")
fail = os.environ.get("PIPY_TEST_FAIL", "")
TERMINAL = {"response.cancelled", "response.completed", "response.done",
    "response.failed", "response.incomplete", "error"}

def note(word, after, items, transport, outcome, key=None, header=None):
    # The prompt's tag letter, the request's place and length (input items),
    # the transport, what happened to the call and, for a sent request, its
    # cache key and session header. The keys stay in this private test
    # directory; the receipt records only which requests share one.
    with closing(sqlite3.connect(root / "effects.sqlite", timeout=30)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS calls (word TEXT, after INT, "
            "items INT, transport TEXT, outcome TEXT, pid INT, key TEXT, "
            "header TEXT)")
        db.execute("INSERT INTO calls VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (word, int(after), items, transport, outcome, os.getpid(), key,
                header))

def shape(body):
    items = [i for i in body.get("input") or () if isinstance(i, dict)]
    text = ""
    for item in items:
        if item.get("role") == "user":
            content = item.get("content")
            if isinstance(content, list):
                text = "".join(p.get("text", "") for p in content
                    if isinstance(p, dict))
            elif isinstance(content, str):
                text = content
    words = text.split()
    after = bool(items) and items[-1].get("type") == "function_call_output"
    return (words[-1] if words else ""), after, len(items)

# The live events; the first one proves the request was delivered.
class Delivered:
    def __init__(self, inner, tag):
        self.inner, self.tag, self.seen = inner, tag, False
    def __iter__(self):
        return self
    def __next__(self):
        event = next(self.inner)
        if not self.seen:
            self.seen = True
            note(*self.tag, "delivered")
        return event
    def close(self):
        close = getattr(self.inner, "close", None)
        if close is not None:
            close()

class Stalled:
    def __init__(self, inner, token, tag):
        self.inner, self.token, self.tag, self.waited = inner, token, tag, False
    def __iter__(self):
        return self
    def __next__(self):
        event = next(self.inner)
        kind = str(getattr(event, "get", dict().get)("type") or "")
        if not self.waited and kind.endswith(".delta"):
            self.waited = True
            note(*self.tag, "streaming")
            say("streaming", word=self.tag[0])
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                if self.token is not None and self.token.cancelled:
                    note(*self.tag, "cancelled")
                    self.close()
                    self.token.raise_if_cancelled()
                time.sleep(0.05)
            note(*self.tag, "stall-timeout")
        return event
    def close(self):
        close = getattr(self.inner, "close", None)
        if close is not None:
            close()

def wrapped(transport, original):
    def call(self, url, *, headers, body, cancel_token=None, **kwargs):
        word, after, items = shape(body)
        tag = (word, after, items, transport)
        marker = root / ("failed-" + word)
        if fail and word == fail and not after and not marker.exists():
            marker.touch()
            note(*tag, "injected-503")
            raise codex.OpenAICodexHTTPStatusError(
                "OpenAI Codex request failed with HTTP status 503.",
                metadata={"http_status": 503})
        # Every request handed to the transport counts against the budget
        # (an upper bound); a response event or an error status proves it
        # was delivered.
        session = headers.get("session-id") or headers.get("session_id")
        note(*tag, "attempt", body.get("prompt_cache_key"), session)
        try:
            result = original(self, url, headers=headers, body=body,
                cancel_token=cancel_token, **kwargs)
        except (urllib.error.HTTPError, codex.OpenAICodexHTTPStatusError):
            note(*tag, "delivered")
            raise
        events = Delivered(
            result.event_stream if transport == "sse" else result, tag)
        if hold and word == hold and after:
            # The whole live answer, up to its terminal event (a websocket
            # stays open after it); only a completed answer is held.
            received, last, kinds = [], None, set()
            for event in events:
                received.append(event)
                get = getattr(event, "get", dict().get)
                if get("type") == "response.output_item.done":
                    kinds.add(getattr(get("item"), "get", dict().get)("type"))
                if get("type") in TERMINAL:
                    response = getattr(get("response"), "get", dict().get)
                    kinds.update(getattr(i, "get", dict().get)("type")
                        for i in response("output") or ())
                    # A completed final answer: a message and no tool call,
                    # streamed or in the terminal response.
                    final = "message" in kinds and "function_call" not in kinds
                    last = (get("type"), response("status"), final)
                    break
            if last in (("response.completed", "completed", True),
                    ("response.done", "completed", True)):
                note(*tag, "held")
                say("inflight", word=word)
                if command() != "release":
                    threading.Event().wait()
            else:
                note(*tag, "hold-incomplete")
            events = iter(received)
        elif stall and word == stall:
            events = Stalled(events, cancel_token, tag)
        if transport == "sse":
            return codex.SseResponse(status_code=result.status_code,
                body=result.body, event_stream=events)
        return events
    return call

codex.UrllibSseHTTPClient.post_sse = wrapped(
    "sse", codex.UrllibSseHTTPClient.post_sse)
codex.WebsocketsSyncClient.post_events = wrapped(
    "websocket", codex.WebsocketsSyncClient.post_events)

def live_profile(workspace):
    import argparse
    from pipy_harness import headless_durable
    from pipy_harness.native.settings import SettingsManager
    args = argparse.Namespace(native_provider=os.environ["PIPY_LIVE_PROVIDER"],
        native_model=os.environ["PIPY_LIVE_MODEL"], thinking=None)
    settings = SettingsManager.for_workspace(workspace, env=dict(os.environ),
        project_trusted=False)
    return headless_durable.headless_profile(args, workspace, settings)

def report(session):
    snapshot = session.snapshot()
    say("snapshot",
        messages=[[type(m).__name__, getattr(m.content, "value", ""),
            bool(getattr(m, "is_error", False))] for m in snapshot.messages],
        usage={"input": snapshot.usage.input_tokens,
            "output": snapshot.usage.output_tokens,
            "cacheRead": snapshot.usage.cache_read_tokens},
        turns=snapshot.user_turn_count)

workspace = Path(os.environ["PIPY_TEST_WORKSPACE"])
argv = json.loads(os.environ["PIPY_TEST_ARGV"])
say("launch")
if argv[0] in ("sdk", "sdk-memory"):
    from pipy_harness.sdk import create_product_session, open_product_session
    profile = live_profile(workspace)
    if argv[0] == "sdk":
        session = open_product_session(workspace=workspace,
            session_path=Path(argv[1]), provider=profile, tools=None)
        prompts = argv[2:]
    else:
        session = create_product_session(workspace=workspace, provider=profile,
            tools=None)
        prompts = argv[1:]
    with session:
        assert type(session).__name__ == "DurableBackedProductSession"
        for prompt in prompts:
            result = session.submit(prompt)
            assert result.provider_failure is None, "provider failure"
        report(session)
    raise SystemExit(0)
from pipy_harness.cli import main as cli_main
tail = [] if argv[0] == "durable" else ["--cwd", str(workspace)]
raise SystemExit(cli_main([*argv, *tail]))
"""

PROGRAM = PRELUDE + LIVE


def prompt(word: str, *, tool: bool = True, note: str = "") -> str:
    """A short prompt whose last word is its tag; the expected answer
    ``done-<tag>`` is not in the prompt's text."""
    lead = f"Note {note}. " if note else ""
    if tool:
        return f"{lead}Call ls once on '.', then answer only: done, hyphen, {word}"
    return f"{lead}Reply with only the word done, a hyphen and the letter {word}"


# A long answer, so the abort meets a stream that has begun.
COUNT = "Count from 1 to 300, one number per line. H"


def shown_tag(word: str) -> str:
    """The text of a tool prompt that no answer repeats."""
    return f"only: done, hyphen, {word}"


def tui_turn(child: TuiChild, ready: int, text: str) -> int:
    """Submit ``text`` and wait for the run to settle: the editor re-arms
    its raw input once on submit and once when the run has ended."""
    child.type(text + "\r")
    submitted = child.wait_for(test_tui_process.READY, after=ready, timeout=WAIT)
    return child.wait_for(test_tui_process.READY, after=submitted, timeout=WAIT)


def answered(word: str, lines: list[str]) -> bool:
    """A shown answer line with ``word``'s marker, not its prompt line."""
    markers = (f"done-{word}".lower(), f"done, hyphen, {word}".lower())
    return any(
        any(m in line.lower() for m in markers) and "only:" not in line
        for line in lines
    )


def calls(root: Path) -> list[tuple[str, int, str, str]]:
    path = root / "effects.sqlite"
    if not path.exists():
        return []
    with closing(sqlite3.connect(path)) as db:
        return list(db.execute("SELECT word, after, transport, outcome FROM calls"))


def cache_keys(root: Path) -> dict[str, list[int]]:
    """Per tag, the cache-key class of each attempted request (0 for none, then
    1, 2, ... in order of first use) and whether the session header carried
    the same key; the keys themselves stay in the test directory."""
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        rows = list(
            db.execute("SELECT word, key, header FROM calls WHERE outcome = 'attempt'")
        )
    classes: dict[str, int] = {}
    by_word: dict[str, list[int]] = {}
    for word, key, header in rows:
        assert key and header == key, "the session header is not the cache key"
        label = 0 if key is None else classes.setdefault(key, len(classes) + 1)
        by_word.setdefault(word, []).append(label)
    return by_word


def first_key(root: Path, word: str) -> str | None:
    """The cache key of the first request of ``word`` (compared in the test
    directory, never written to the receipt)."""
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        row = db.execute(
            "SELECT key FROM calls WHERE word = ? AND outcome = 'attempt'", (word,)
        ).fetchone()
    assert row is not None, f"no request of {word}"
    return row[0]


def turns(messages: list[dict]) -> list[dict[str, Any]]:
    """Each user turn: its successful and failed tool results and its last
    assistant row's stop reason and whether it has text."""
    result: list[dict[str, Any]] = []
    for message in messages:
        if message["role"] == "user":
            result.append({"ok": 0, "errors": 0, "stop": None, "text": False})
        elif result and message["role"] == "toolResult":
            result[-1]["errors" if message.get("isError") else "ok"] += 1
        elif result and message["role"] == "assistant":
            result[-1]["stop"] = message.get("stopReason")
            result[-1]["text"] = bool(rpc_texts([message]))
    return result


def answer_of(messages: list[dict], tag: str) -> str:
    """The text of the last assistant row after the user row with ``tag``."""
    (start,) = [
        i
        for i, m in enumerate(messages)
        if m["role"] == "user" and tag in rpc_texts([m])[0]
    ]
    text = ""
    for message in messages[start + 1 :]:
        if message["role"] == "user":
            break
        if message["role"] == "assistant" and rpc_texts([message]):
            text = rpc_texts([message])[0]
    return text


def assert_painted_after(lines: list[str], tag: str, answer: str) -> None:
    """The terminal shows the committed ``answer`` below the prompt ``tag``."""
    first = answer.strip().splitlines()[0].strip()
    assert first, "no committed answer"
    row = once(lines, tag)
    # The answer's own row: the whole line, not a mention in a reasoning or
    # tool row.
    assert [line for line in lines[row + 1 :] if line.strip() == first], (tag, first)


def assert_answered(turn: dict[str, Any], *, tool: bool) -> None:
    """The turn ended with a successful answer, after a successful tool call
    when it asked for one."""
    assert turn["stop"] == "stop" and turn["text"], turn
    assert turn["errors"] == 0, turn
    if tool:
        assert turn["ok"] >= 1, turn


def resent_once(root: Path, word: str) -> bool:
    """The held (cut) request of ``word`` reached the provider exactly twice:
    once before the kill, once on resume (same place and length)."""
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        rows = list(db.execute("SELECT word, after, items, outcome FROM calls"))
    (held,) = [r[:3] for r in rows if r[0] == word and r[3] == "held"]
    # Deliveries, not attempts: a resume whose websocket fails to open and
    # falls back to SSE makes one more attempt but the same delivery.
    return sum(1 for r in rows if r[:3] == held and r[3] == "delivered") == 2


def provider_calls(root: Path) -> list[str]:
    """Every request handed to the live transport, in order: the tag, with
    ``+`` for a request after a tool result."""
    return [
        word + ("+" if after else "")
        for word, after, _, outcome in calls(root)
        if outcome == "attempt"
    ]


def outcomes(root: Path) -> list[tuple[str, str]]:
    return [(word, outcome) for word, _, _, outcome in calls(root)]


def assistants(messages: list[dict]) -> list[dict]:
    return [m for m in messages if m["role"] == "assistant"]


def usage_sum(messages: list[dict]) -> dict[str, int]:
    total = Counter[str]()
    for message in assistants(messages):
        for key in ("input", "output", "cacheRead", "cacheWrite"):
            total[key] += int(message["usage"][key])
    return dict(total)


def usage_tuples(messages: list[dict]) -> list[tuple[int, int, int]]:
    return [
        (m["usage"]["input"], m["usage"]["output"], m["usage"]["cacheRead"])
        for m in assistants(messages)
    ]


def json_messages(out: str) -> list[dict]:
    return [
        e["message"]
        for e in map(json.loads, out.splitlines())
        if e["type"] == "message_end"
    ]


def live_env() -> dict[str, str]:
    return {
        "PIPY_AUTH_DIR": str(AUTH),
        "PIPY_LIVE_PROVIDER": PROVIDER,
        "PIPY_LIVE_MODEL": MODEL,
    }


def mode(root: Path, workspace: Path, argv: list[str], **kwargs: Any) -> Mode:
    return Mode(root, workspace, argv, **live_env(), **kwargs)


def run(root: Path, workspace: Path, argv: list[str], **kwargs: Any) -> tuple:
    child = mode(root, workspace, argv, **kwargs)
    try:
        assert child.event()["event"] == "launch"
        return child.finish(timeout=WAIT * 2)
    finally:
        child.close()


def tui(root: Path, workspace: Path, argv: list[str], **extra: str) -> TuiChild:
    return TuiChild(
        PROGRAM,
        root,
        PIPY_TEST_ARGV=json.dumps([*argv, *TOOLS]),
        PIPY_TEST_WORKSPACE=str(workspace),
        **{ENV: "1"},
        **live_env(),
        **extra,
    )


def sdk(root: Path, workspace: Path, argv: list[str]) -> dict:
    child = mode(root, workspace, argv)
    try:
        assert child.event()["event"] == "launch"
        snapshot = child.event(timeout=WAIT * 2)
        code, _, err = child.finish(timeout=WAIT)
    finally:
        child.close()
    assert code == 0 and SENTINEL not in err, err
    return snapshot


def ends(count: int):
    seen = [0]

    def predicate(record: dict) -> bool:
        if record.get("type") == "agent_end":
            seen[0] += 1
        return seen[0] >= count

    return predicate


def final_reopen(
    root: Path, workspace: Path, sid: str, imported: int = 0
) -> tuple[list, list, dict]:
    """A completed reopen over ``--mode rpc``: replayed keys, messages and
    statistics; nothing reaches the provider."""
    sent = provider_calls(root)
    child = mode(root, workspace, [*RPC_TOOLS, "--session", sid])
    try:
        assert child.event()["event"] == "launch"
        state = child.ask({"id": "s", "type": "get_state"})["data"]
        assert state["sessionId"] == sid and state["pendingMessageCount"] == 0
        listed = child.ask({"id": "m", "type": "get_messages"})["data"]["messages"]
        assert state["messageCount"] == len(listed)
        stats = child.ask({"id": "t", "type": "get_session_stats"})["data"]
        keys = [r["durableKey"] for r in child.records if "durableKey" in r]
        code, _, err = child.finish(timeout=WAIT)
    finally:
        child.close()
    assert code == 0 and SENTINEL not in err, err
    assert provider_calls(root) == sent
    # The statistics are the committed samples, as every answer carries them.
    total = usage_sum(listed[imported:])
    assert {k: stats["tokens"][k] for k in total} == total
    assert stats["tokens"]["total"] == sum(total.values())
    return keys, listed, stats


# The receipt's path of each live test.
PATH_OF = {
    "test_live_fresh_store_handed_forward": "fresh_store",
    "test_live_migrated_session_handed_back": "migrated_session",
    "test_live_clone_fork_and_memory": "clone_fork_memory",
}


class Receipt:
    """The content-free facts of the live runs. A passing run replaces its
    path's facts; every run, a failed one too, is added to ``runs`` with its
    provider calls, so the budget counts them all."""

    def __init__(self) -> None:
        self.paths: dict[str, dict[str, Any]] = {}
        self.runs: list[dict[str, Any]] = []

    def run(self, test: str, root: Path, passed: bool) -> None:
        self.runs.append(
            {
                "path": PATH_OF[test],
                "provider_calls": len(provider_calls(root)),
                "result": "pass" if passed else "failed",
            }
        )
        if passed:
            # The run that supplies the path's facts (numbered on write).
            self.paths[PATH_OF[test]]["run"] = len(self.runs)

    def path(self, name: str, root: Path, **facts: Any) -> None:
        records = calls(root)
        self.paths[name] = {
            **facts,
            "provider_calls": sum(1 for r in records if r[3] == "attempt"),
            "transports": dict(
                sorted(Counter(r[2] for r in records if r[3] == "attempt").items())
            ),
            "transport_events": dict(
                sorted(
                    Counter(
                        r[3] for r in records if r[3] not in ("attempt", "delivered")
                    ).items()
                )
            ),
        }

    def write(self) -> None:
        if not RECEIPT:
            return
        # The tested tree is this base plus the uncommitted or unmerged
        # change; a worker branch's own commits are never recorded.
        revision = subprocess.run(
            ["git", "merge-base", "HEAD", "origin/main"],
            cwd=Path(__file__).parent,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        existing: dict[str, Any] = {}
        target = Path(RECEIPT)
        if target.exists():
            existing = json.loads(target.read_text())
        before = existing.get("runs", [])
        # Only this format is extended: numbered runs and each path naming
        # the run that supplied it.
        assert [r.get("id") for r in before] == list(range(1, len(before) + 1))
        for name, facts in existing.get("paths", {}).items():
            assert type(facts.get("run")) is int, f"{name} names no run id"
            supplier = [r for r in before if r["id"] == facts["run"]]
            assert len(supplier) == 1, f"{name} names no run of the ledger"
            assert supplier[0].get("path") == name, f"{name} names another run"
            assert supplier[0].get("provider_calls") == facts.get("provider_calls")
        runs = [*before]
        for number, entry in enumerate(self.runs, len(before) + 1):
            runs.append({"id": number, **entry})
        for facts in self.paths.values():
            facts["run"] += len(before)
        paths = {**existing.get("paths", {}), **self.paths}
        # Hand-kept sections (findings, not_live) stay as they are.
        value = {
            "findings": [],
            "not_live": {},
            **existing,
            "runs": runs,
            "provider_calls_total": sum(r["provider_calls"] for r in runs),
            "schema_version": 1,
            "slice": "DE44g-live",
            "provider": PROVIDER,
            "model": MODEL,
            "policy": {ENV: "1", "kill_switch": "0 where a step names it"},
            "base_revision": revision,
            "date": time.strftime("%Y-%m-%d", time.gmtime()),
            "paths": dict(sorted(paths.items())),
            "provider_calls": sum(p["provider_calls"] for p in paths.values()),
        }
        target.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
        self.paths.clear()
        self.runs.clear()


RECEIPT_FACTS = Receipt()


@pytest.fixture
def live(tmp_path, monkeypatch, request):
    tmp_path = tmp_path.resolve()
    for name in ("home", "config", "state"):
        (tmp_path / name).mkdir()
    workspace = tmp_path / "work"
    workspace.mkdir()
    (workspace / "notes.txt").write_text("rehearsal workspace\n")
    for name, value in rehearsal_module.environment(tmp_path, "1").items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(rehearsal_module, "PROGRAM", PROGRAM)
    monkeypatch.setattr(test_tui_process, "ROWS", 200)
    assert (AUTH / "openai-codex.json").exists(), "no openai-codex credentials"
    failed = request.session.testsfailed
    yield tmp_path, workspace
    passed = request.session.testsfailed == failed
    RECEIPT_FACTS.run(request.node.originalname, tmp_path, passed)
    if not passed:
        RECEIPT_FACTS.paths.clear()
    RECEIPT_FACTS.write()


def kill(child: Any) -> None:
    os.kill(child.process.pid, signal.SIGKILL)
    assert child.process.wait(timeout=30) == -signal.SIGKILL


def test_live_fresh_store_handed_forward(live):
    root, workspace = live
    diagnostics: list[str] = []
    states: dict[str, Any] = {}

    # 1. TUI: a new store; its answer request after the tool round is
    #    received live and the process is killed before it commits.
    first = tui(root, workspace, [], PIPY_TEST_HOLD="A")
    try:
        assert first.event()["event"] == "launch"
        first.ready_after(b"(new store)")
        first.type(prompt("A", note=SENTINEL) + "\r")
        assert first.event(timeout=WAIT)["word"] == "A"
        kill(first)
    finally:
        first.close()
    (store,) = stores(root)
    assert store.parent == bucket(root, workspace)
    sid = store.stem.split("_", 1)[1]
    assert provider_calls(root) == ["A", "A+"]
    states["admission_and_cut"] = "tui created the store; killed after the live answer"

    # 2. Print resumes: A's answer request is sent again once, then B.
    code, out, err = run(root, workspace, ["-p", "-c", *TOOLS, prompt("B")])
    assert code == 0, err
    diagnostics.append(err)
    assert resent_once(root, "A")
    assert provider_calls(root)[:4] == ["A", "A+", "A+", "B"]
    print_answered = answered("B", out.splitlines())

    # 3. RPC holds C after its tool round; a steered D is queued.
    writer = mode(root, workspace, [*RPC_TOOLS, "-c"], PIPY_TEST_HOLD="C")
    try:
        assert writer.event()["event"] == "launch"
        state = writer.ask({"id": "s0", "type": "get_state"})["data"]
        assert (state["sessionId"], state["sessionFile"]) == (sid, str(store))
        started = writer.ask({"id": "C", "type": "prompt", "message": prompt("C")})
        assert started["data"] == {"disposition": "started"}
        assert writer.event(timeout=WAIT)["word"] == "C"
        # D asks for no tool, so the run D and E share makes one tool round.
        steer = writer.ask(
            {"id": "D", "type": "steer", "message": prompt("D", tool=False)}
        )
        assert steer["data"]["disposition"] == "queued"
        state = writer.ask({"id": "s1", "type": "get_state"})["data"]
        assert state["isStreaming"] is True and state["pendingMessageCount"] == 1
        listed = writer.ask({"id": "m", "type": "get_messages"})["data"]["messages"]
        keys = [r["durableKey"] for r in writer.records if "durableKey" in r]
        assert_live_sidecars(store)
        # A competing writer refuses before admission; the viewer sees the
        # same messages, queue and keys and refuses a write.
        code, out, err = run(root, workspace, ["-p", "-c", *TOOLS, prompt("X")])
        assert (code, out, err) == (1, "", "pipy: durable session unavailable: busy\n")
        viewed = viewer_rpc(
            root,
            store,
            workspace,
            [
                {"id": "v", "type": "prompt", "message": "viewer"},
                {"id": "s", "type": "get_state"},
                {"id": "m", "type": "get_messages"},
            ],
        )
        (refused,) = [r for r in viewed if r.get("id") == "v"]
        assert refused["error"] == "read_only"
        (seen,) = [r for r in viewed if r.get("id") == "s"]
        assert seen["data"]["pendingMessageCount"] == 1
        (messages,) = [r for r in viewed if r.get("id") == "m"]
        assert messages["data"]["messages"] == listed
        assert [r["durableKey"] for r in viewed if "durableKey" in r] == keys
        kill(writer)
        assert writer.process.stderr is not None
        diagnostics.append(writer.process.stderr.read().decode())
    finally:
        writer.close()
    assert provider_calls(root)[-2:] == ["C", "C+"]
    after_c = len(provider_calls(root))

    # 4. JSON under the kill switch, mid-recovery: the store still opens
    #    durably; C's answer is sent again, D and E share the next run.
    code, out, err = run(
        root, workspace, ["--mode", "json", "-c", *TOOLS, prompt("E")], policy="0"
    )
    assert code == 0, err
    diagnostics.append(err)
    runs = json_runs(out)
    assert [r[0] for r in runs] == [prompt("C"), prompt("D", tool=False)]
    assert runs[1][1] == prompt("E")
    json_usage = usage_tuples(json_messages(out))
    json_tools = [json.loads(x)["type"] for x in out.splitlines()].count(
        "tool_execution_end"
    )
    assert json_tools >= 2
    # C's answer request was cut once and sent again once.
    assert resent_once(root, "C")
    assert provider_calls(root)[after_c : after_c + 2] == ["C+", "E"]
    states["kill_switch_mid_recovery"] = "json under 0 recovered the cut run"

    # 5. The ordinary SDK opens the exact store and answers F.
    snapshot = sdk(root, workspace, ["sdk", str(store), prompt("F")])

    # 6. The TUI reopens with ``-c``: every row once; G answers.
    last = tui(root, workspace, ["-c"])
    try:
        assert last.event()["event"] == "launch"
        ready = last.wait_for(shown_tag("F").encode(), timeout=WAIT)
        ready = last.wait_for(test_tui_process.READY, after=ready, timeout=WAIT)
        tui_turn(last, ready, prompt("G"))
        last.type("\x04")
        assert last.exited(timeout=WAIT) == 0
        lines = screen_rows(last)
    finally:
        last.close()
    tags = {w: shown_tag(w) for w in "BCEFG"} | {"D": "and the letter D"}
    painted = [once(lines, SENTINEL)]
    painted += [once(lines, tags[w]) for w in "BCDEFG"]
    assert painted == sorted(painted)
    tui_answered = answered("G", lines)

    # 7. RPC: H is aborted mid-stream (live cancel). RPC answers ``abort``
    #    once the run's cleanup has retired, after its ``agent_end``
    #    (DE43c4).
    canceller = mode(root, workspace, [*RPC_TOOLS, "-c"], PIPY_TEST_STALL="H")
    try:
        assert canceller.event()["event"] == "launch"
        assert canceller.ask({"id": "H", "type": "prompt", "message": COUNT})["success"]
        assert canceller.event(timeout=WAIT)["event"] == "streaming"
        assert canceller.ask({"id": "a", "type": "abort"})["success"] is True
        ended = [r for r in canceller.records if r.get("type") == "agent_end"]
        assert len(ended) == 1
        state = canceller.ask({"id": "s", "type": "get_state"})["data"]
        assert (state["isStreaming"], state["pendingMessageCount"]) == (False, 0)
        code, _, err = canceller.finish(timeout=WAIT)
    finally:
        canceller.close()
    assert code == 0, err
    diagnostics.append(err)
    assert ("H", "cancelled") in outcomes(root)
    assert provider_calls(root)[-1] == "H"

    # 8. A completed reopen: every view reads the same conversation.
    replayed, messages, stats = final_reopen(root, workspace, sid)
    listed_texts = rpc_texts(messages)
    assert listed_texts == viewer_texts(store, workspace)
    users = [m for m in messages if m["role"] == "user"]
    assert len(users) == 8  # A–H, each once
    assert replayed[: len(keys)] == keys
    assert replayed == viewer_keys(root, store, workspace)
    # JSON's answers carry the committed samples.
    final_usage = usage_tuples(messages)
    position = 0
    for sample in json_usage:
        position = final_usage.index(sample, position) + 1
    # The SDK snapshot counts the cached prompt tokens with the input.
    upto = next(
        i
        for i, m in enumerate(messages)
        if m["role"] == "user" and shown_tag("G") in rpc_texts([m])[0]
    )
    before_g = usage_sum(messages[:upto])
    assert snapshot["usage"] == {
        "input": before_g["input"] + before_g["cacheRead"],
        "output": before_g["output"],
        "cacheRead": before_g["cacheRead"],
    }
    results = tool_results(messages)
    aborted = [m for m in assistants(messages) if m.get("stopReason") == "aborted"]
    # Each turn answered after a successful tool call; D's turn is E's run,
    # H was aborted before any answer.
    by_word = dict(zip("ABCDEFGH", turns(messages), strict=True))
    for word in "ABCEFG":
        assert_answered(by_word[word], tool=True)
    # The terminal painted G's committed answer below its prompt.
    assert_painted_after(lines, shown_tag("G"), answer_of(messages, shown_tag("G")))
    assert by_word["D"]["stop"] is None
    assert by_word["H"]["stop"] in (None, "aborted") and by_word["H"]["ok"] == 0
    assert stores(root) == [store]
    assert not list(root.rglob("*.jsonl"))
    assert_private(root, store, *diagnostics)

    RECEIPT_FACTS.path(
        "fresh_store",
        root,
        modes={
            "tui_new_store_killed": "pass",
            "print_resume": "pass",
            "rpc_held_steer_killed": "pass",
            "competing_writer": "busy",
            "read_only_viewer": "same messages, queue and keys; write refused",
            "json_kill_switch_recovery": "pass",
            "sdk_sqlite_exact_open": "pass",
            "tui_reopen": "pass",
            "rpc_cancel_mid_stream": "pass",
            "completed_reopen": "pass",
        },
        durable_states=dict(
            states,
            resume_after_cut="cut answer requests sent again once (A, C)",
            keys="held writer = viewer = reopen prefix",
            reopen_calls=0,
        ),
        tool_results=len(results),
        user_messages=len(users),
        assistant_messages=stats["assistantMessages"],
        aborted_answers=len(aborted),
        answer_markers={"print": print_answered, "tui": tui_answered},
        usage=stats["tokens"],
        requests=Counter(provider_calls(root)).total(),
    )


def migrate(root: Path, workspace: Path, action: str) -> dict:
    code, out, err = run(
        root,
        workspace,
        [
            "durable",
            "migrate",
            action,
            "--session",
            LEGACY,
            "--workspace",
            str(workspace),
            "--format",
            "json",
            *(["--provider", PROVIDER, "--model", MODEL] if action == "stage" else ()),
        ],
    )
    assert code == 0 and err == "", err
    assert SENTINEL not in out
    return json.loads(out)


def test_live_migrated_session_handed_back(live):
    root, workspace = live
    diagnostics: list[str] = []
    source = legacy_tree(root, workspace)
    frozen = source.read_bytes()
    staged = migrate(root, workspace, "stage")
    (store,) = stores(root)
    assert (staged["selected"], staged["store"]) == ("jsonl", str(store))
    assert migrate(root, workspace, "validate")["entries"] == 6
    active = migrate(root, workspace, "activate")
    assert (active["selected"], active["generation"]) == ("sqlite", 1)
    imported = [f"legacy question {SENTINEL}", "legacy answer"]
    imported += ["legacy follow-up", "legacy reply"]

    # 1. The SDK through the frozen tree's path.
    snapshot = sdk(root, workspace, ["sdk", str(source), prompt("A")])
    shown = [m[1] for m in snapshot["messages"] if m[0] != "AgentToolResultMessage"]
    assert [t for t in shown if t][:5] == [*imported, prompt("A")]
    assert source.read_bytes() == frozen
    assert provider_calls(root)[:2] == ["A", "A+"]

    # 2. RPC by ID, killed after B's live answer was received.
    writer = mode(
        root, workspace, [*RPC_TOOLS, "--session", LEGACY], PIPY_TEST_HOLD="B"
    )
    try:
        assert writer.event()["event"] == "launch"
        state = writer.ask({"id": "s0", "type": "get_state"})["data"]
        assert (state["sessionId"], state["sessionFile"]) == (LEGACY, str(store))
        listed = writer.ask({"id": "m0", "type": "get_messages"})["data"]["messages"]
        assert rpc_texts(listed)[:4] == imported
        assert writer.ask({"id": "B", "type": "prompt", "message": prompt("B")})[
            "data"
        ] == {"disposition": "started"}
        assert writer.event(timeout=WAIT)["word"] == "B"
        assert_live_sidecars(store)
        kill(writer)
        assert writer.process.stderr is not None
        diagnostics.append(writer.process.stderr.read().decode())
    finally:
        writer.close()

    # 3. JSON with ``-c`` resends B's answer request, then C.
    code, out, err = run(root, workspace, ["--mode", "json", "-c", *TOOLS, prompt("C")])
    assert code == 0, err
    diagnostics.append(err)
    runs = json_runs(out)
    assert [r[0] for r in runs] == [prompt("B"), prompt("C")]
    assert not [t for t in imported if t in out]
    json_usage = usage_tuples(json_messages(out))

    # 4. Print by unique prefix.
    code, out, err = run(
        root, workspace, ["-p", "--session", LEGACY[:10], *TOOLS, prompt("D")]
    )
    assert code == 0, err
    diagnostics.append(err)

    # 5. The TUI paints the imported branch once above the durable rows.
    last = tui(root, workspace, ["-c"])
    try:
        assert last.event()["event"] == "launch"
        ready = last.wait_for(shown_tag("D").encode(), timeout=WAIT)
        ready = last.wait_for(test_tui_process.READY, after=ready, timeout=WAIT)
        tui_turn(last, ready, prompt("E"))
        last.type("\x04")
        assert last.exited(timeout=WAIT) == 0
        lines = screen_rows(last)
    finally:
        last.close()
    rows = [once(lines, t) for t in [SENTINEL, "legacy answer", "legacy reply"]]
    rows += [once(lines, shown_tag(w)) for w in "ABCDE"]
    assert rows == sorted(rows)
    assert not [x for x in lines if "abandoned side" in x]

    # 6. RPC by ID: R's first request fails with an injected HTTP 503 before
    #    anything is sent; the generation's retry reaches the provider.
    retrier = mode(
        root, workspace, [*RPC_TOOLS, "--session", LEGACY], PIPY_TEST_FAIL="R"
    )
    try:
        assert retrier.event()["event"] == "launch"
        retried = retrier.ask(
            {"id": "R", "type": "prompt", "message": prompt("R", tool=False)}
        )
        assert retried["data"] == {"disposition": "started"}, retried
        retrier.record(ends(1), timeout=WAIT)
        retry_events = sorted(
            {r["type"] for r in retrier.records if "retry" in str(r.get("type"))}
        )
        code, _, err = retrier.finish(timeout=WAIT)
    finally:
        retrier.close()
    assert code == 0, err
    diagnostics.append(err)
    retry_tail = [o for o in outcomes(root) if o[0] == "R"]
    assert retry_tail[:2] == [("R", "injected-503"), ("R", "attempt")], retry_tail

    # 7. A completed reopen.
    replayed, messages, stats = final_reopen(
        root, workspace, LEGACY, imported=len(imported)
    )
    listed_texts = rpc_texts(messages)
    assert listed_texts[:4] == imported
    assert listed_texts == viewer_texts(store, workspace)
    assert replayed == viewer_keys(root, store, workspace)
    results = tool_results(messages)
    users = [m for m in messages[len(imported) :] if m["role"] == "user"]
    assert len(users) == 6  # A–E and R
    calls_before_reverse = provider_calls(root)
    assert resent_once(root, "B")
    # Each turn answered after a successful tool call, R after its retry.
    by_word = dict(zip("ABCDER", turns(messages[len(imported) :]), strict=True))
    for word in "ABCDE":
        assert_answered(by_word[word], tool=True)
    assert_painted_after(lines, shown_tag("E"), answer_of(messages, shown_tag("E")))
    assert_answered(by_word["R"], tool=False)
    # JSON's answers carry the committed samples.
    final_usage = usage_tuples(messages)
    position = 0
    for sample in json_usage:
        position = final_usage.index(sample, position) + 1
    # The SDK snapshot (after A) counts the cached prompt tokens with the
    # input.
    upto = next(
        i
        for i, m in enumerate(messages)
        if m["role"] == "user" and shown_tag("B") in rpc_texts([m])[0]
    )
    after_a = usage_sum(messages[len(imported) : upto])
    assert snapshot["usage"] == {
        "input": after_a["input"] + after_a["cacheRead"],
        "output": after_a["output"],
        "cacheRead": after_a["cacheRead"],
    }

    # 8. Reverse exports every durable turn to the tree; afterwards under
    #    ``1`` ``-c`` asks for a choice and the store refuses a writer.
    reversed_ = migrate(root, workspace, "reverse")
    assert (reversed_["selected"], reversed_["generation"]) == ("jsonl", 2)
    exported = branch_texts(source)
    assert exported[:4] == imported
    assert [t for t in exported if t in map(prompt, "ABCDE")] == [*map(prompt, "ABCDE")]
    assert stat.S_IMODE(source.stat().st_mode) == 0o600
    retained = store.read_bytes()
    code, out, err = run(root, workspace, ["-p", "-c", *TOOLS, "after"])
    assert (code, out) == (2, "") and "is a legacy session" in err
    diagnostics.append(err)
    code, out, err = run(
        root, workspace, ["-p", "--session", str(store), *TOOLS, "after"]
    )
    assert (code, out) == (2, "") and "an import stage, not a session" in err
    diagnostics.append(err)
    assert store.read_bytes() == retained
    assert provider_calls(root) == calls_before_reverse
    assert_private(root, store, *diagnostics)

    RECEIPT_FACTS.path(
        "migrated_session",
        root,
        modes={
            "migrate_stage_validate_activate": "pass",
            "sdk_through_frozen_tree_path": "pass",
            "rpc_by_id_killed": "pass",
            "json_resume": "pass",
            "print_by_prefix": "pass",
            "tui_imported_branch_once": "pass",
            "rpc_retry_after_injected_503": "pass",
            "completed_reopen": "pass",
            "reverse_then_choice_and_stage_refusal": "pass",
        },
        durable_states={
            "route_generation": [1, 2],
            "resume_after_cut": "B's answer request sent again once",
            "reopen_calls": 0,
        },
        tool_results=len(results),
        user_messages=len(users),
        assistant_messages=stats["assistantMessages"],
        retry_events=retry_events,
        usage=stats["tokens"],
        requests=len(calls_before_reverse),
    )


def test_live_clone_fork_and_memory(live):
    root, workspace = live
    # RPC: a new tool-free session, cloned and forked; each child answers.
    child = mode(root, workspace, RPC_PLAIN)
    try:
        assert child.event()["event"] == "launch"
        ask = child.ask
        assert ask({"id": "K", "type": "prompt", "message": prompt("K", tool=False)})[
            "success"
        ]
        child.record(ends(1), timeout=WAIT)
        parent = ask({"id": "s", "type": "get_state"})["data"]
        assert ask({"id": "c", "type": "clone"}).get("data") == {"cancelled": False}
        clone = ask({"id": "s2", "type": "get_state"})["data"]
        assert clone["sessionId"] != parent["sessionId"]
        assert clone["messageCount"] == parent["messageCount"]
        assert ask({"id": "L", "type": "prompt", "message": prompt("L", tool=False)})[
            "success"
        ]
        child.record(ends(1), timeout=WAIT)
        points = ask({"id": "g", "type": "get_fork_messages"})["data"]["messages"]
        point = points[0]
        assert ask({"id": "f", "type": "fork", "entryId": point["entryId"]})["success"]
        fork = ask({"id": "s3", "type": "get_state"})["data"]
        assert fork["sessionId"] not in (parent["sessionId"], clone["sessionId"])
        assert ask({"id": "M", "type": "prompt", "message": prompt("M", tool=False)})[
            "success"
        ]
        child.record(ends(1), timeout=WAIT)
        fork_after = ask({"id": "s4", "type": "get_state"})["data"]
        code, _, err = child.finish(timeout=WAIT)
    finally:
        child.close()
    assert code == 0 and SENTINEL not in err, err
    assert provider_calls(root) == ["K", "L", "M"]

    # The parent reopened by ID in another process answers P.
    code, out, err = run(
        root,
        workspace,
        [
            "-p",
            "--session",
            parent["sessionId"],
            *TOOLS,
            "--no-tools",
            prompt("P", tool=False),
        ],
    )
    assert code == 0 and out.strip(), err
    parent_texts = viewer_texts(Path(parent["sessionFile"]), workspace)
    clone_texts = viewer_texts(Path(clone["sessionFile"]), workspace)
    fork_texts = viewer_texts(Path(fork["sessionFile"]), workspace)
    assert parent_texts[0] == prompt("K", tool=False) and len(parent_texts) == 4
    assert parent_texts[2] == prompt("P", tool=False)
    assert clone_texts[:2] == parent_texts[:2] and len(clone_texts) == 4
    assert fork_texts[-2] == prompt("M", tool=False)
    assert len(stores(root)) == 3
    for path, words in (
        (parent["sessionFile"], "KP"),
        (clone["sessionFile"], "KL"),
        (fork["sessionFile"], "M"),
    ):
        messages = [
            r
            for r in viewer_rpc(
                root, Path(path), workspace, [{"id": "m", "type": "get_messages"}]
            )
            if r.get("type") == "response"
        ][0]["data"]["messages"]
        shown = turns(messages)[-len(words) :]
        for turn in shown:
            assert_answered(turn, tool=False)

    # The ordinary SDK's ephemeral session: Memory, with the built-in tools.
    snapshot = sdk(root, workspace, ["sdk-memory", prompt("N")])
    kinds = [m[0] for m in snapshot["messages"]]
    memory_tools = kinds.count("AgentToolResultMessage")
    assert snapshot["turns"] == 1 and memory_tools >= 1
    # Each ``ls`` call succeeded.
    assert not [
        m for m in snapshot["messages"] if m[0] == "AgentToolResultMessage" and m[2]
    ]
    assert kinds[-1] == "AgentAssistantMessage" and snapshot["messages"][-1][1]
    assert snapshot["usage"]["output"] > 0
    assert len(stores(root)) == 3
    assert provider_calls(root)[4:6] == ["N", "N+"]

    # Cache and session identity on the wire: one cache key per session,
    # kept across processes (P reopens K's store) and new for each child and
    # for the ephemeral session; the session header carries the same key
    # (``cache_keys`` checks it).
    keys = cache_keys(root)
    assert all(label > 0 for labels in keys.values() for label in labels), keys
    assert keys["K"] == keys["P"]
    distinct = {keys["K"][0], keys["L"][0], keys["M"][0], keys["N"][0]}
    assert len(distinct) == 4 and set(keys["N"]) == {keys["N"][0]}, keys
    key_is_session_id = first_key(root, "K") == parent["sessionId"]

    RECEIPT_FACTS.path(
        "clone_fork_memory",
        root,
        modes={
            "rpc_new_store": "pass",
            "rpc_clone_answers": "pass",
            "rpc_fork_answers": "pass",
            "print_reopen_by_id": "pass",
            "sdk_memory_ephemeral_with_tools": "pass",
        },
        durable_states={
            "identities": 3,
            "fork_message_count_after_answer": fork_after["messageCount"],
            "memory_store_files": 0,
            "cache_key_classes": {w: keys[w] for w in "KLMPN"},
            "cache_key_kept_across_processes": True,
            "cache_key_new_per_child_and_ephemeral_session": True,
            "cache_key_is_the_public_session_id": key_is_session_id,
            "session_header_equals_cache_key": True,
        },
        tool_results=memory_tools,
        requests=len(provider_calls(root)),
    )
