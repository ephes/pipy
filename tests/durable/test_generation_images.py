"""Tool result images in a durable request, as the ordinary loop sends them.

A model without image input gets Pi ``transformMessages``'s placeholder for
each run of tool result images; with ``images.blockImages`` set every image
becomes Pi ``convertToLlmWithBlockImages``'s placeholder. The committed
entries keep the images, and a model that takes images gets them.
"""

import json
from dataclasses import replace

import pytest
from generation_support import SPEC, Wire, agent_of, completion, definition, seed

from pipy_harness.native.agent.content import (
    ImageContent,
    ProductContent,
    TextContent,
)
from pipy_harness.native.agent.messages import (
    BLOCKED_IMAGE_PLACEHOLDER,
    NON_VISION_TOOL_IMAGE_PLACEHOLDER,
    AgentAssistantMessage,
    AgentToolCall,
    AgentToolResultMessage,
    AgentUserMessage,
)
from pipy_harness.native.durable.canonical_codec import (
    decode_canonical,
    encode_canonical,
)
from pipy_harness.native.durable.generation import message_entry
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension, Hook, Registry
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import EntryQuery
from pipy_harness.native.image_attachment import ProviderImageAttachment

IMAGE = ImageContent("aW1hZ2UtYnl0ZXM=", "image/png")
VISION = replace(SPEC, input=("text", "image"))

RESULT = AgentToolResultMessage(
    "pipy-tool-request-1",
    "read",
    ProductContent("before\nafter"),
    "call:0",
    blocks=(TextContent("before"), IMAGE, IMAGE, TextContent("after")),
)

HISTORY = (
    AgentUserMessage(ProductContent("look")),
    AgentAssistantMessage(
        ProductContent(""),
        tool_calls=(AgentToolCall("call:0", "read", ProductContent("{}")),),
    ),
    RESULT,
)


def _session(kind, tmp_path):
    if kind == "memory":
        return Session(MemoryStorage())
    return Session(open_sqlite_storage(str(tmp_path / "images.sqlite"), mode="create"))


def _run(kind, tmp_path, attachments=(), hooks=None, **kwargs):
    session = _session(kind, tmp_path)
    initial = seed(tmp_path, ("read",))
    initial = replace(
        initial, request=replace(initial.request, attachments=attachments)
    )
    wire = Wire()
    if hooks is not None:
        registry = Registry()
        registry.install(Extension("audit", hooks=(Hook("pi.generation", hooks),)))
        kwargs["agent"] = AgentSource(registry)
    task = definition(tmp_path, wire, **kwargs)
    try:
        conversation = session.commit(
            lambda tx: tx.create_conversation({"kind": "ownerless"})
        ).id
        for message in HISTORY:
            session.commit(
                lambda tx, m=message: tx.append_entry(conversation, message_entry(m))
            )
        task_id = session.commit(
            lambda tx: tx.create_task(
                task,
                encode_canonical(initial),
                ownership={"kind": "conversation"},
                conversation_id=conversation,
            )
        )
        done, _ = completion(session, task_id)
        scheduler = TaskScheduler(session, [task], agent=agent_of([task]))
        scheduler.open()
        scheduler.resume()
        assert done.wait(10)
        entries = session.commit(
            lambda tx: tx.scan_entries(
                EntryQuery({"conversationId": conversation}), 100
            )
        ).items
        stored = next(
            decode_canonical(e.to_tree()["model"][0])
            for e in entries
            if e.to_tree()["kind"] == "pi.tool-result"
        )
    finally:
        session.close(timeout=10)
    assert len(wire.calls) == 1
    # The committed entry keeps its images whatever was sent.
    assert stored == RESULT
    return wire.calls[0][1]["body"]["messages"]


def _tool_text(messages):
    (tool,) = [m for m in messages if m["role"] == "tool"]
    return tool["content"]


def _has_image(messages):
    return IMAGE.data in json.dumps(messages)


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_model_without_image_input_gets_the_ordinary_placeholder(kind, tmp_path):
    messages = _run(kind, tmp_path)
    assert not _has_image(messages)
    # One placeholder for the run of two images, in its place.
    assert _tool_text(messages) == "\n".join(
        ("before", NON_VISION_TOOL_IMAGE_PLACEHOLDER, "after")
    )


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_block_images_sends_the_blocked_placeholder(kind, tmp_path):
    messages = _run(kind, tmp_path, spec=VISION, block_images=True)
    assert not _has_image(messages)
    assert _tool_text(messages) == "\n".join(
        ("before", BLOCKED_IMAGE_PLACEHOLDER, "after")
    )


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_model_with_image_input_gets_the_images(kind, tmp_path):
    messages = _run(kind, tmp_path, spec=VISION)
    assert _has_image(messages)


ATTACHMENT = ProviderImageAttachment(
    "image/png", "YXR0YWNoZWQ=", 8, "sha", "fixture.png"
)


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_block_images_replaces_an_attachment_with_a_user_line(kind, tmp_path):
    messages = _run(
        kind, tmp_path, attachments=(ATTACHMENT,), spec=VISION, block_images=True
    )
    assert ATTACHMENT.data_base64 not in json.dumps(messages)
    # The latest user message says so, as ``with_user_images_blocked`` does.
    assert messages[1] == {
        "role": "user",
        "content": f"look\n{BLOCKED_IMAGE_PLACEHOLDER}",
    }


def test_the_product_profile_passes_block_images(tmp_path):
    from pipy_harness.sdk import DurableProviderProfile

    profile = DurableProviderProfile(
        SPEC, auth_path=tmp_path / "auth.json", env={}, block_images=True
    )
    assert profile._driver.block_images is True
    default = DurableProviderProfile(SPEC, auth_path=tmp_path / "auth.json", env={})
    assert default._driver.block_images is False


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
@pytest.mark.parametrize(
    ("options", "placeholder"),
    [
        ({}, NON_VISION_TOOL_IMAGE_PLACEHOLDER),
        ({"spec": VISION, "block_images": True}, BLOCKED_IMAGE_PLACEHOLDER),
    ],
)
def test_before_provider_request_hooks_see_the_placeholder(
    kind, tmp_path, options, placeholder
):
    seen = []

    def observe(request, api, context):
        (result,) = [
            m
            for m in request["payload"].messages
            if isinstance(m, AgentToolResultMessage)
        ]
        seen.append((result.content.value, result.blocks))

    messages = _run(kind, tmp_path, hooks={"beforeProviderRequest": observe}, **options)
    assert seen == [("\n".join(("before", placeholder, "after")), ())]
    assert not _has_image(messages)
