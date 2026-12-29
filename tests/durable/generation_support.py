"""Isolated fixed-wire support shared by actual DE07 execution probes."""

import threading
import weakref
from pathlib import Path

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentUserMessage
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.catalog import NativeModelSpec
from pipy_harness.native.durable.canonical_codec import encode_canonical
from pipy_harness.native.durable.generation import define_generation, message_entry
from pipy_harness.native.durable.session_core import CommitCallback
from pipy_harness.native.http import JsonResponse
from pipy_harness.native.models import ProviderRequest
from pipy_harness.native.tools.base import ToolDefinition

SPEC = NativeModelSpec("openai", "gpt-test", "Test", "openai-completions")


# How long a held wire waits for its release. Longer than any wait of a test
# while it holds one, so a slow machine never lets the answer through early.
HOLD_SECONDS = 120


class Wire:
    def __init__(self, calls=(), *, failure=False, content="done"):
        self.calls = []
        self.content = content
        self.tool_calls = tuple(calls)
        self.failure = failure
        self.entered = threading.Event()
        self.release = threading.Event()
        self.release.set()

    def post_json(self, url, **kwargs):
        self.calls.append((url, kwargs))
        self.entered.set()
        assert self.release.wait(HOLD_SECONDS)
        if self.failure:
            raise RuntimeError("private transport header must never persist")
        message = {"content": self.content}
        if self.tool_calls:
            message["tool_calls"] = [
                {
                    "id": f"call:{i}",
                    "type": "function",
                    "function": {"name": name, "arguments": ' { "x":  1 } '},
                }
                for i, name in enumerate(self.tool_calls)
            ]
        return JsonResponse(
            200,
            {
                "choices": [
                    {
                        "message": message,
                        "finish_reason": "tool_calls" if self.tool_calls else "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 20,
                    "completion_tokens": 10,
                    "total_tokens": 30,
                    "prompt_tokens_details": {"cached_tokens": 4},
                    "completion_tokens_details": {"reasoning_tokens": 3},
                },
            },
        )


def definition(tmp_path, wire, **kwargs):
    """A fixture generation; ``agent`` (an AgentSource) makes it read an
    agent and is remembered for the scheduler that runs it (DE23b)."""
    source = kwargs.pop("agent", None)
    return remember(
        define_generation(
            kwargs.pop("spec", SPEC),
            auth_path=tmp_path / "auth.json",
            env={},
            runtime_api_key="fixture-key",
            http_client=wire,
            agent=source is not None,
            **kwargs,
        ),
        source,
    )


# The agent source each fixture generation is meant to run with, keyed by
# its abort callable, so the scheduler running it is bound to it (DE23b).
AGENTS: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def remember(generation, agent):
    if agent is not None:
        AGENTS[generation.abort] = agent
    return generation


def agent_of(definitions):
    """The agent source of the ``pi.generation`` among ``definitions``."""
    return next(
        (AGENTS.get(d.abort) for d in definitions if d.name == "pi.generation"),
        None,
    )


def seed(tmp_path, tools=()):
    return snapshot_provider_request(
        ProviderRequest(
            "system",
            "input",
            "openai",
            "gpt-test",
            Path(tmp_path),
            available_tools=tuple(
                ToolDefinition(name, name, {"type": "object"}) for name in tools
            ),
        )
    )


def admit(session, task, snapshot):
    conversation = session.commit(
        lambda tx: tx.create_conversation({"kind": "ownerless"})
    ).id
    source = session.commit(
        lambda tx: tx.append_entry(
            conversation, message_entry(AgentUserMessage(ProductContent("input")))
        )
    )
    task_id = session.commit(
        lambda tx: tx.create_task(
            task,
            encode_canonical(snapshot),
            ownership={"kind": "conversation"},
            conversation_id=conversation,
        )
    )
    return conversation, source.id, task_id


def completion(session, task_id):
    done = threading.Event()
    publications = []

    def observe(publication):
        for change in publication.changes:
            if hasattr(change, "to_tree"):
                value = change.to_tree()
                if value["type"] == "task" and value["value"]["id"] == task_id:
                    if value["value"]["state"]["status"] in ("terminal", "waiting"):
                        publications.append(publication)
                        done.set()

    session.observe_commits(CommitCallback(observe))
    return done, publications
