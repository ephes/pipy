"""Tool result images in a durable request, as the ordinary loop sends them.

A model without image input gets Pi ``transformMessages``'s placeholder for
each run of tool result images; with ``images.blockImages`` set every image
becomes Pi ``convertToLlmWithBlockImages``'s placeholder. The committed
entries keep the images, and a model that takes images gets them.
"""

import json
from dataclasses import replace

import pytest
from generation_support import (
    SPEC,
    Wire,
    admit,
    agent_of,
    completion,
    definition,
    seed,
)
from test_de17_generation import Deferred, owners  # noqa: F401 - fixture
from test_de17_scheduler_sleep import Timers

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


def _admit(session, task, initial):
    conversation = session.commit(
        lambda tx: tx.create_conversation({"kind": "ownerless"})
    ).id
    for message in HISTORY:
        session.commit(
            lambda tx, m=message: tx.append_entry(conversation, message_entry(m))
        )
    return session.commit(
        lambda tx: tx.create_task(
            task,
            encode_canonical(initial),
            ownership={"kind": "conversation"},
            conversation_id=conversation,
        )
    )


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
def test_a_block_images_getter_is_read_once_per_dispatch(kind, tmp_path):
    # The ordinary loop reads images.blockImages per request: one definition
    # follows the setting as it changes between two dispatches.
    setting = [False]
    reads = []

    def blocked():
        reads.append(setting[0])
        return setting[0]

    session = _session(kind, tmp_path)
    initial = seed(tmp_path, ("read",))
    wire = Wire()
    task = definition(tmp_path, wire, spec=VISION, block_images=blocked)
    try:
        scheduler = TaskScheduler(session, [task], agent=agent_of([task]))
        scheduler.open()
        for value in (False, True):
            setting[0] = value
            task_id = _admit(session, task, initial)
            done, _ = completion(session, task_id)
            scheduler.resume()
            assert done.wait(10)
    finally:
        session.close(timeout=10)
    assert reads == [False, True]
    (first, second) = (call[1]["body"]["messages"] for call in wire.calls)
    assert _has_image(first)
    assert not _has_image(second)
    assert _tool_text(second) == "\n".join(
        ("before", BLOCKED_IMAGE_PLACEHOLDER, "after")
    )


@pytest.mark.parametrize("kind", ["memory", "sqlite"])
@pytest.mark.parametrize("answer", ["yes", None, RuntimeError("settings")])
def test_a_failing_block_images_getter_sends_nothing(kind, tmp_path, answer):
    def blocked():
        if isinstance(answer, Exception):
            raise answer
        return answer

    session = _session(kind, tmp_path)
    wire = Wire()
    task = definition(tmp_path, wire, spec=VISION, block_images=blocked)
    try:
        scheduler = TaskScheduler(session, [task], agent=agent_of([task]))
        scheduler.open()
        task_id = _admit(session, task, seed(tmp_path, ("read",)))
        done, publications = completion(session, task_id)
        scheduler.resume()
        assert done.wait(10)
    finally:
        session.close(timeout=10)
    assert wire.calls == []
    (state,) = [
        change.to_tree()["value"]["state"]
        for change in publications[-1].changes
        if hasattr(change, "to_tree") and change.to_tree()["type"] == "task"
    ]
    # The fixed incompatible fault; the getter's own error stays private.
    assert state["status"] == "terminal"
    assert state["outcome"]["status"] == "faulted"
    assert "settings" not in json.dumps(state)


def test_the_product_profile_takes_a_block_images_getter(tmp_path):
    from pipy_harness.sdk import DurableProviderProfile, UnsupportedDurableCapability

    def getter():
        return True

    profile = DurableProviderProfile(
        SPEC, auth_path=tmp_path / "auth.json", env={}, block_images=getter
    )
    assert profile._driver.block_images is getter
    with pytest.raises(UnsupportedDurableCapability):
        DurableProviderProfile(
            SPEC, auth_path=tmp_path / "auth.json", env={}, block_images="yes"
        )


def test_a_failing_getter_on_a_deferred_poll_cancels_the_remote_job(
    owners,  # noqa: F811 - the imported fixture
    tmp_path,
):
    # The getter is read again for a poll; failing there, it must not leave
    # the outstanding remote job behind.
    setting = [False]

    def blocked():
        if setting[0] is None:
            raise RuntimeError("settings")
        return setting[0]

    clock, remote = Timers(), Deferred()
    task = definition(
        tmp_path, Wire(), spec=VISION, deferred=remote, block_images=blocked
    )
    session, scheduler = owners(task, clock)
    _, _, task_id = admit(session, task, seed(tmp_path))
    done, _ = completion(session, task_id)
    scheduler.resume()
    alarm = clock.armed.get(timeout=5)
    assert remote.requests == 1
    setting[0] = None
    clock.advance_to(alarm.at)
    alarm.late_fire()
    assert done.wait(5)
    state = session.commit(lambda tx: tx.task(task_id)).to_tree()["state"]
    assert state["outcome"]["status"] == "faulted"
    assert remote.polls == [] and remote.cancelled == ["job-47"]
