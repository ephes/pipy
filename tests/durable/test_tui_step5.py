"""DE42 process acceptance, step 5, where the durable side supports it.

Same real PTY harness as ``test_tui_process`` (private HOME, config, theme,
session root, store and effects database).

- Retry of A after B (DE19c): A fails, B answers in the TUI; the operator
  authorizes A's retry headless. A reopened TUI names the selected run it
  cannot resume on its own and takes no prompt that the waiting retry would
  refuse; after the headless selected resume a reopen paints A's retry answer
  once, as an attempt of A's run, and runs nothing.
- Stored-stream boundary (DE26): SIGKILL the TUI while A's answer streams,
  after the deferred partial was stored. The reopen converts only the stored
  partial into one aborted answer, asks the provider again and paints A's
  answer once.

Not covered here (no durable capability yet): abort of a running run (the
product session has no abort; DE16l is scheduler-only), a subagent tool call
(DE31), the session picker (a durable store is opened by exact path) and
tree/fork (DE28/DE30); see docs/durable-tui.md.
"""

from __future__ import annotations

import asyncio
import os
import signal
import sys

import pytest
from test_tui_process import (
    LAUNCH,
    PRELUDE,
    TuiChild,
    rows,
    screen_rows,
    stored,
)

from pipy_harness.native.agent.messages import AgentAssistantMessage, AgentUserMessage
from pipy_harness.sdk import DurableRunSelection, open_durable_product_session

pytestmark = pytest.mark.skipif(
    sys.platform.startswith("win"), reason="POSIX PTY acceptance"
)

NONCE = "c" * 32

# Answers "answer-for <last word of the last user prompt>"; the prompt whose
# last word is $PIPY_TEST_FAIL fails for good (HTTP 400).
ANSWERING = r"""
sys.path.insert(0, sys.argv[2])
import copy
from pathlib import Path
from generation_support import SPEC, JsonResponse, Wire
from pipy_harness.sdk import DurableProviderProfile
root = Path(sys.argv[1])
class Answering(Wire):
    def post_json(self, url, **kwargs):
        response = super().post_json(url, **kwargs)
        users = [m for m in kwargs["body"]["messages"] if m["role"] == "user"]
        text = users[-1]["content"]
        if isinstance(text, list):
            text = "".join(part.get("text", "") for part in text)
        word = text.split()[-1]
        if os.environ.get("PIPY_TEST_FAIL") == word:
            return JsonResponse(400, {"error": {"message": "Invalid request"}})
        body = copy.deepcopy(dict(response.body))
        body["choices"][0]["message"]["content"] = "answer-for " + word
        return JsonResponse(200, body)
wire = Answering()
profile = DurableProviderProfile(SPEC, auth_path=root / "auth.json", env={},
    runtime_api_key="fixture-key", http_client=wire)
registry = {}
"""

# The first provider call streams two deltas into the deferred partial and
# never returns; the Session's deadline store reports once the partial is in
# Storage, then holds until SIGKILL.
STREAMING = r"""
import threading
from pipy_harness.native.durable import generation, session_core
from pipy_harness.native.durable.generation import PARTIAL_DOC, partial_blocks
class Stream:
    supports_tool_calls = True
    name, model_id = "openai", "gpt-test"
    def complete(self, request, **kwargs):
        kwargs["stream_sink"]("partial ")
        kwargs["stream_sink"]("text")
        threading.Event().wait()
generation.reconstruct_provider = lambda *a, **kw: Stream()
_store_holds = session_core.Session._store_holds
def _reported(self):
    _store_holds(self)
    say("stored")
    threading.Event().wait()
session_core.Session._store_holds = _reported
"""

PROGRAM = PRELUDE + ANSWERING + LAUNCH
STREAMED = PRELUDE + ANSWERING + STREAMING + LAUNCH


def private(root):
    for name in ("home", "config", "state"):
        (root / name).mkdir()


def finish(child: TuiChild) -> list[str]:
    child.type("\x04")
    assert child.process.wait(timeout=60) == 0
    child._drainer.join(timeout=10)
    return screen_rows(child)


def once(lines: list[str], text: str) -> int:
    found = [i for i, line in enumerate(lines) if text in line]
    assert len(found) == 1, (text, lines)
    return found[0]


def answering_profile(root):
    from generation_support import SPEC, JsonResponse, Wire

    from pipy_harness.sdk import DurableProviderProfile

    class Answer(Wire):
        def __init__(self):
            super().__init__()
            self.requests = 0

        def post_json(self, url, **kwargs):
            self.requests += 1
            response = super().post_json(url, **kwargs)
            body = dict(response.body)
            body["choices"][0]["message"]["content"] = "answer-for retried A"
            return JsonResponse(200, body)

    wire = Answer()
    return wire, DurableProviderProfile(
        SPEC,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
    )


def a_and_b_generations(root):
    snapshot = stored(root)
    users = [(eid, m) for eid, _, m in rows(snapshot) if type(m) is AgentUserMessage]
    assert [m.content.value for _, m in users] == ["prompt A", "prompt B"]
    runs = {link.input_entry_id: link.run_id for link in snapshot.runs}
    return runs[users[0][0]], runs[users[1][0]]


def test_retry_of_a_after_b_paints_on_a_run_once(tmp_path):
    private(tmp_path)
    store = tmp_path / "product.sqlite"
    # 1. A fails for good, B answers.
    child = TuiChild(PROGRAM, tmp_path, PIPY_TEST_FAIL="A")
    try:
        assert child.event()["event"] == "launch"
        ready = child.ready_after(b"(new store)")
        child.type("prompt A\r")
        failed = child.ready_after(b"HTTP status 400", after=ready)
        child.type("prompt B\r")
        child.ready_after(b"answer-for B", after=failed)
        finish(child)
    finally:
        child.close()
    gen_a, gen_b = a_and_b_generations(tmp_path)

    # 2. The operator authorizes A's retry headless; nothing runs yet.
    wire, profile = answering_profile(tmp_path)

    async def authorize():
        product = await open_durable_product_session(
            store, workspace=tmp_path, profile=profile, tools={}
        )
        try:
            return await product.authorize_retry(gen_a, nonce=NONCE)
        finally:
            await product.close()

    retry = asyncio.run(asyncio.wait_for(authorize(), 60))
    assert wire.requests == 0

    # 3. Reopen: the TUI names the selected run and runs nothing; a prompt
    # is not admitted behind the waiting retry.
    before = rows(stored(tmp_path))
    child = TuiChild(PROGRAM, tmp_path)
    try:
        assert child.event()["event"] == "launch"
        waiting = child.ready_after(b"An authorized retry waits")
        child.type("prompt C\r")
        child.ready_after(b"An authorized retry waits", after=waiting)
        lines = finish(child)
    finally:
        child.close()
    # The notice names the selected task (wrapped on screen).
    assert f"--task {retry.new_task_id} --resolution-nonce" in " ".join(
        line.strip() for line in lines
    )
    assert not any("prompt C" in line for line in lines)
    assert rows(stored(tmp_path)) == before

    # 4. The headless selected resume runs the retry on A's run.
    async def resume():
        product = await open_durable_product_session(
            store, workspace=tmp_path, profile=profile, tools={}
        )
        try:
            return await product.resume(DurableRunSelection(retry.new_task_id, NONCE))
        finally:
            await product.close()

    result = asyncio.run(asyncio.wait_for(resume(), 60))
    assert result.inspection.outcome == "completed"
    assert wire.requests == 1

    # 5. Reopen: A's retry answer shows once, after B's, and nothing runs.
    child = TuiChild(PROGRAM, tmp_path)
    try:
        assert child.event()["event"] == "launch"
        child.ready_after(b"answer-for retried A")
        lines = finish(child)
    finally:
        child.close()
    a, error = once(lines, "prompt A"), once(lines, "HTTP status 400")
    b, b_answer = once(lines, "prompt B"), once(lines, "answer-for B")
    retried = once(lines, "answer-for retried A")
    assert a < error < b < b_answer < retried
    assert wire.requests == 1
    snapshot = stored(tmp_path)
    links = {link.task_id: link for link in snapshot.runs}
    assert links[retry.new_task_id].run_id == gen_a != gen_b
    answers = {
        by: m.content.value
        for _, by, m in rows(snapshot)
        if type(m) is AgentAssistantMessage
    }
    assert answers[retry.new_task_id] == "answer-for retried A"
    assert answers[gen_b] == "answer-for B"


def test_kill_at_a_stored_stream_boundary_reopens_with_one_answer(tmp_path):
    private(tmp_path)
    child = TuiChild(STREAMED, tmp_path)
    try:
        assert child.event()["event"] == "launch"
        child.ready_after(b"(new store)")
        child.type("prompt A\r")
        assert child.event()["event"] == "stored"
        os.kill(child.process.pid, signal.SIGKILL)
        assert child.process.wait(timeout=30) == -signal.SIGKILL
    finally:
        child.close()
    killed = rows(stored(tmp_path))
    assert [type(m) for _, _, m in killed] == [AgentUserMessage]

    child = TuiChild(PROGRAM, tmp_path)
    try:
        assert child.event()["event"] == "launch"
        child.ready_after(b"answer-for A")
        lines = finish(child)
    finally:
        child.close()
    # The aborted partial is painted once, between A and A's answer.
    assert (
        once(lines, "prompt A")
        < once(lines, "partial text")
        < once(lines, "answer-for A")
    )
    snapshot = stored(tmp_path)
    assistants = [m for _, _, m in rows(snapshot) if type(m) is AgentAssistantMessage]
    # The stored partial became one aborted answer; the reissued request
    # answered A.
    assert [m.content.value for m in assistants] == ["partial text", "answer-for A"]
    assert assistants[0].stop_reason == "aborted"

    # A second reopen runs nothing and paints the same rows once.
    child = TuiChild(PROGRAM, tmp_path)
    try:
        assert child.event()["event"] == "launch"
        child.ready_after(b"answer-for A")
        again = finish(child)
    finally:
        child.close()
    once(again, "answer-for A")
    assert rows(stored(tmp_path)) == rows(snapshot)
