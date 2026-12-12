"""DE44n/DE44o: image attachments on the ordinary durable RPC route.

A ``prompt``, ``steer`` or ``follow_up`` with ``images`` is admitted and its
user message stores them as Pi does (``content: [text, ...images]``, Pi
durable's ``UserInput``; a queued input keeps them in its inbox item). The
provider receives them as Pi sends them (DE44o): each user message carries
its own images after its text in every request's history, a tool round's
and a later turn's too. Recovery re-prepares from the stored message, so a
kill between admission and the provider call sends them in one request. The
ordinary image limits refuse before admission. Memory, SQLite and a
reopened SQLite store.
"""

from __future__ import annotations

import base64
import json
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from test_ordinary_rpc import (  # noqa: F401 - fixture
    BASE,
    ENV,
    TOOLS,
    Ordinary,
    ask,
    ends,
    isolate,
    isolated,
    parse,
    stores,
)

from pipy_harness import cli, durable_cli, headless_durable, rpc_durable
from pipy_harness.native.agent.messages import (
    BLOCKED_IMAGE_PLACEHOLDER,
    NON_VISION_USER_IMAGE_PLACEHOLDER,
)
from pipy_harness.native.catalog import NativeModelSpec
from pipy_harness.native.durable import sqlite
from pipy_harness.native.http import JsonResponse
from pipy_harness.native.image_attachment import (
    MAX_IMAGE_ATTACHMENT_BYTES,
    MAX_IMAGE_ATTACHMENTS_PER_TURN,
)
from pipy_harness.sdk import DurableProviderProfile

SUPPORT = str(Path(__file__).parent)
VISION = NativeModelSpec(
    "anthropic", "claude-test", "Test", "anthropic-messages", input=("text", "image")
)
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + bytes(range(16))
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"jfif-fixture"
PNG = base64.b64encode(PNG_BYTES).decode()
JPEG = base64.b64encode(JPEG_BYTES).decode()


def image(data: str, mime: str = "image/png") -> dict:
    return {"type": "image", "data": data, "mimeType": mime}


def sent_image(data: str, mime: str) -> dict:
    """The ordinary Anthropic adapter's block for one attachment."""
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": mime, "data": data},
    }


class VisionWire:
    """An Anthropic Messages fixture wire; ``tool_first`` answers the first
    request with one ``ls`` call."""

    def __init__(self, *, tool_first: bool = False, fail_first: int = 0) -> None:
        self.calls: list[dict] = []
        self.tool_first = tool_first
        # The first request answers this HTTP status (0: none).
        self.fail_first = fail_first
        self.entered = threading.Event()
        self.release = threading.Event()
        self.release.set()

    def close(self) -> None:
        """The cancel token's closeable: unblock the held call."""
        self.release.set()

    def post_json(self, url, **kwargs):
        self.calls.append(json.loads(json.dumps(kwargs["body"])))
        token = kwargs.get("cancel_token")
        if token is not None:
            # As a real client: a cancelled turn shuts the held call down.
            token.register(self)
        self.entered.set()
        assert self.release.wait(10)
        if token is not None:
            token.raise_if_cancelled()
        if self.fail_first and len(self.calls) == 1:
            error = {"type": "error", "error": {"type": "x", "message": "fixture"}}
            return JsonResponse(self.fail_first, error)
        if self.tool_first and len(self.calls) == 1:
            content = [{"type": "tool_use", "id": "toolu_1", "name": "ls", "input": {}}]
            stop = "tool_use"
        else:
            content = [{"type": "text", "text": "done"}]
            stop = "end_turn"
        return JsonResponse(
            200,
            {
                "content": content,
                "stop_reason": stop,
                "usage": {"input_tokens": 2, "output_tokens": 1},
            },
        )


def vision_profile(
    root: Path, wire, spec: NativeModelSpec = VISION, **options
) -> DurableProviderProfile:
    return DurableProviderProfile(
        spec,
        auth_path=root / "auth.json",
        env={},
        runtime_api_key="fixture-key",
        http_client=wire,
        **options,
    )


def use_vision(wire, root: Path, **options) -> None:
    """Every profile the route builds is the vision profile on ``wire``."""
    durable_cli.build_profile = lambda command, settings=None: vision_profile(
        root, wire, **options
    )
    headless_durable.headless_profile = lambda args, workspace, settings: (
        vision_profile(root, wire, **options)
    )


def _part(part: dict) -> dict:
    # The adapter's prompt-cache marker on the last block is no content.
    return {k: v for k, v in part.items() if k != "cache_control"}


def last_user(body: dict) -> list:
    users = [m for m in body["messages"] if m["role"] == "user"]
    return [_part(part) for part in users[-1]["content"]]


def sent_images(body: dict) -> list:
    """Every image block of a request, wherever it rides."""
    return [
        _part(part)
        for message in body["messages"]
        if isinstance(message["content"], list)
        for part in message["content"]
        if part.get("type") == "image"
    ]


def user_messages(messages: list[dict]) -> list:
    return [m["content"] for m in messages if m["role"] == "user"]


def sent_users(body: dict) -> list:
    """Each user message of a request, its blocks without cache markers."""
    return [
        [_part(part) for part in message["content"]]
        for message in body["messages"]
        if message["role"] == "user"
    ]


def text(value: str) -> dict:
    return {"type": "text", "text": value}


SENT_FIRST = [
    text("look"),
    sent_image(PNG, "image/png"),
    sent_image(JPEG, "image/jpeg"),
]


FIRST = [{"type": "text", "text": "look"}, image(PNG), image(JPEG, "image/jpeg")]


@pytest.mark.parametrize("flags", [(), ("--no-session",)])
def test_a_prompt_with_images_is_stored_sent_and_replayed(tmp_path, monkeypatch, flags):
    monkeypatch.setenv(ENV, "1")
    wire = VisionWire()
    use_vision(wire, tmp_path)
    rpc = Ordinary(tmp_path, *BASE, *flags)
    try:
        prompt = {
            "id": "p",
            "type": "prompt",
            "message": "look",
            "images": [image(PNG), image(JPEG, "image/jpeg")],
        }
        assert ask(rpc, prompt)["data"] == {"disposition": "started"}
        events = rpc.until(lambda r: r.get("type") == "agent_end")
        (stored,) = [
            e["message"]["content"]
            for e in events
            if e["type"] == "message_end" and e["message"]["role"] == "user"
        ]
        assert stored == FIRST
        # A later turn's history carries the earlier message with its images.
        assert ask(rpc, {"id": "q", "type": "prompt", "message": "again"})["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
        assert user_messages(messages) == [FIRST, [{"type": "text", "text": "again"}]]
        keyed = [r for r in rpc.seen if "durableKey" in r]
    finally:
        assert rpc.close() == 0
    first, second = wire.calls
    # Pi's user content blocks: the images after the message's text.
    assert sent_users(first) == [SENT_FIRST]
    # As Pi: every later request's history keeps them (DE44o).
    assert sent_users(second) == [SENT_FIRST, [text("again")]]
    if flags:
        return
    # A reopened store replays the same rows and runs nothing.
    monkeypatch.setenv(ENV, "0")
    again = Ordinary(tmp_path, *BASE, "-c")
    try:
        replay = again.until(ends(2))
        listed = ask(again, {"id": "m", "type": "get_messages"})["data"]["messages"]
        assert len(wire.calls) == 2
        # A turn on the reopened store sends the stored images again.
        assert ask(again, {"id": "r", "type": "prompt", "message": "third"})["success"]
        again.until(lambda r: r.get("type") == "agent_end")
    finally:
        assert again.close() == 0
    assert replay == keyed
    assert listed == messages
    third = wire.calls[2]
    assert sent_users(third) == [SENT_FIRST, [text("again")], [text("third")]]


@pytest.mark.parametrize("flags", [(), ("--no-session",)])
def test_a_tool_round_sends_the_images_again(tmp_path, monkeypatch, flags):
    monkeypatch.setenv(ENV, "1")
    wire = VisionWire(tool_first=True)
    use_vision(wire, tmp_path)
    rpc = Ordinary(tmp_path, *TOOLS, *flags)
    try:
        prompt = {
            "id": "p",
            "type": "prompt",
            "message": "look",
            "images": [image(PNG)],
        }
        assert ask(rpc, prompt)["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
    finally:
        assert rpc.close() == 0
    first, second = wire.calls
    assert sent_users(first) == [[text("look"), sent_image(PNG, "image/png")]]
    # As Pi: the tool round's history keeps the user message's image (DE44o).
    assert sent_users(second)[0] == [text("look"), sent_image(PNG, "image/png")]
    assert sent_images(second) == [sent_image(PNG, "image/png")]


@pytest.mark.parametrize("flags", [(), ("--no-session",)])
def test_steer_and_follow_up_keep_their_images(tmp_path, monkeypatch, flags):
    monkeypatch.setenv(ENV, "1")
    wire = VisionWire()
    use_vision(wire, tmp_path)
    wire.release.clear()
    rpc = Ordinary(tmp_path, *BASE, *flags)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "first"})["success"]
        assert wire.entered.wait(10)
        steer = {
            "id": "s",
            "type": "steer",
            "message": "steered",
            "images": [image(PNG)],
        }
        assert ask(rpc, steer)["data"]["disposition"] == "queued"
        follow = {
            "id": "f",
            "type": "follow_up",
            "message": "later",
            "images": [image(JPEG, "image/jpeg")],
        }
        assert ask(rpc, follow)["data"]["disposition"] == "queued"
        wire.release.set()
        rpc.until(ends(2))
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
    finally:
        wire.release.set()
        assert rpc.close() == 0
    assert user_messages(messages) == [
        [{"type": "text", "text": "first"}],
        [{"type": "text", "text": "steered"}, image(PNG)],
        [{"type": "text", "text": "later"}, image(JPEG, "image/jpeg")],
    ]
    # Both are placed at the final boundary and start one run (DE19b); as
    # Pi, each message carries its own images (DE44o).
    first, placed = wire.calls
    assert sent_images(first) == []
    assert sent_users(placed) == [
        [text("first")],
        [text("steered"), sent_image(PNG, "image/png")],
        [text("later"), sent_image(JPEG, "image/jpeg")],
    ]


def test_a_retried_request_sends_the_images_again(tmp_path, monkeypatch):
    """A retryable failure re-sends the turn's request with its images."""
    monkeypatch.setenv(ENV, "1")
    wire = VisionWire(fail_first=503)
    use_vision(wire, tmp_path)
    rpc = Ordinary(tmp_path, *BASE, "--no-session")
    try:
        prompt = {
            "id": "p",
            "type": "prompt",
            "message": "look",
            "images": [image(PNG)],
        }
        assert ask(rpc, prompt)["success"]
        rpc.until(lambda r: r.get("type") == "agent_end" and not r["willRetry"])
    finally:
        assert rpc.close() == 0
    failed, retried = wire.calls
    assert sent_images(failed) == sent_images(retried) == [sent_image(PNG, "image/png")]


def test_a_prompt_after_a_failed_image_run_keeps_the_earlier_image(
    tmp_path, monkeypatch
):
    """The failed answer is skipped on the wire; the failed run's user
    message stays in the history with its image, as in Pi (DE44o)."""
    monkeypatch.setenv(ENV, "1")
    wire = VisionWire(fail_first=400)
    use_vision(wire, tmp_path)
    rpc = Ordinary(tmp_path, *BASE, "--no-session")
    try:
        prompt = {
            "id": "p",
            "type": "prompt",
            "message": "look",
            "images": [image(PNG)],
        }
        assert ask(rpc, prompt)["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
        assert ask(rpc, {"id": "q", "type": "prompt", "message": "again"})["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
    finally:
        assert rpc.close() == 0
    failed, again = wire.calls
    assert sent_users(failed) == [[text("look"), sent_image(PNG, "image/png")]]
    assert sent_users(again)[0] == [text("look"), sent_image(PNG, "image/png")]
    assert last_user(again) == [text("again")]


def test_a_prompt_after_an_aborted_image_run_keeps_the_earlier_image(
    tmp_path, monkeypatch
):
    """An abort before the provider answers leaves no answer entry; the
    aborted run's user message keeps its image in the next history."""
    monkeypatch.setenv(ENV, "1")
    wire = VisionWire()
    use_vision(wire, tmp_path)
    wire.release.clear()
    rpc = Ordinary(tmp_path, *BASE, "--no-session")
    try:
        prompt = {
            "id": "p",
            "type": "prompt",
            "message": "look",
            "images": [image(PNG)],
        }
        assert ask(rpc, prompt)["success"]
        assert wire.entered.wait(10)
        # The abort shuts the held call down (the wire's cancel token).
        assert ask(rpc, {"id": "a", "type": "abort"})["success"] is True
        assert ask(rpc, {"id": "q", "type": "prompt", "message": "again"})["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
    finally:
        wire.release.set()
        assert rpc.close() == 0
    # The aborted run left only its user message.
    assert [m["role"] for m in messages] == ["user", "user", "assistant"]
    aborted, again = wire.calls
    assert sent_users(aborted) == [[text("look"), sent_image(PNG, "image/png")]]
    assert sent_users(again) == [
        [text("look"), sent_image(PNG, "image/png")],
        [text("again")],
    ]


def test_inputs_placed_together_each_send_all_their_images(tmp_path, monkeypatch):
    """A steer and a follow-up of four images each start one run; each was
    admitted within the per-input limits and, as Pi, the request has no
    image budget of its own (DE44o)."""
    monkeypatch.setenv(ENV, "1")
    wire = VisionWire()
    use_vision(wire, tmp_path)
    wire.release.clear()
    rpc = Ordinary(tmp_path, *BASE, "--no-session")
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "first"})["success"]
        assert wire.entered.wait(10)
        for kind, data in (("steer", PNG), ("follow_up", JPEG)):
            mime = "image/png" if data == PNG else "image/jpeg"
            command = {
                "id": kind,
                "type": kind,
                "message": kind,
                "images": [image(data, mime)] * 4,
            }
            assert ask(rpc, command)["data"]["disposition"] == "queued"
        wire.release.set()
        rpc.until(ends(2))
    finally:
        wire.release.set()
        assert rpc.close() == 0
    _first, placed = wire.calls
    assert sent_users(placed)[1:] == [
        [text("steer"), *[sent_image(PNG, "image/png")] * 4],
        [text("follow_up"), *[sent_image(JPEG, "image/jpeg")] * 4],
    ]


@pytest.mark.parametrize(
    ("steered", "followed", "expected"),
    [
        # Two equal inputs: each sends its image.
        ([PNG], [PNG], [PNG, PNG]),
        # The steer's image is sent when an equal text-only follow-up joins it.
        ([JPEG], [], [JPEG]),
    ],
    ids=["equal-inputs", "equal-text-only-follow-up"],
)
def test_equal_inputs_of_one_run_each_send_their_images(
    tmp_path, monkeypatch, steered, followed, expected
):
    """Equal inputs: each message carries its own images (DE44n review
    round 2; by construction since DE44o)."""
    monkeypatch.setenv(ENV, "1")
    wire = VisionWire()
    use_vision(wire, tmp_path)
    wire.release.clear()
    rpc = Ordinary(tmp_path, *BASE, "--no-session")

    def blocks(datas):
        return [image(d, "image/png" if d == PNG else "image/jpeg") for d in datas]

    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "first"})["success"]
        assert wire.entered.wait(10)
        for kind, datas in (("steer", steered), ("follow_up", followed)):
            command = {"id": kind, "type": kind, "message": "same"}
            command["images"] = blocks(datas)
            assert ask(rpc, command)["data"]["disposition"] == "queued"
        wire.release.set()
        rpc.until(ends(2))
    finally:
        wire.release.set()
        assert rpc.close() == 0
    _first, placed = wire.calls
    assert sent_images(placed) == [
        sent_image(d, "image/png" if d == PNG else "image/jpeg") for d in expected
    ]
    assert sent_users(placed)[1:] == [
        [
            text("same"),
            *(sent_image(d, "image/jpeg" if d == JPEG else "image/png") for d in datas),
        ]
        for datas in (steered, followed)
    ]


TOO_LARGE = base64.b64encode(
    PNG_BYTES + bytes(MAX_IMAGE_ATTACHMENT_BYTES - len(PNG_BYTES) + 1)
).decode()
NEAR_LIMIT = base64.b64encode(
    PNG_BYTES + bytes(MAX_IMAGE_ATTACHMENT_BYTES - len(PNG_BYTES))
).decode()


@pytest.mark.parametrize(
    ("images", "error"),
    [
        ("not-a-list", "invalid_request"),
        (["not-a-block"], "invalid_request"),
        ([{"type": "text", "text": "x"}], "invalid_request"),
        ([{"type": "image", "data": PNG}], "invalid_request"),
        ([image("%%%not base64%%%")], "invalid_request"),
        ([image(PNG)] * 50, "images: attachment_budget_exhausted"),
        ([image(PNG, "image/jpeg")], "images: unsupported_or_non_image_type"),
        ([image("aGk=")], "images: unsupported_or_non_image_type"),
        (
            [image(base64.b64encode(b"BM" + bytes(20)).decode(), "image/bmp")],
            "images: unsupported_or_non_image_type",
        ),
        ([image(TOO_LARGE)], "images: oversized_image"),
        (
            [image(PNG)] * (MAX_IMAGE_ATTACHMENTS_PER_TURN + 1),
            "images: attachment_budget_exhausted",
        ),
        ([image(NEAR_LIMIT)] * 4, "images: attachment_budget_exhausted"),
    ],
)
@pytest.mark.parametrize("flags", [(), ("--no-session",)])
def test_the_ordinary_image_limits_refuse_before_admission(
    tmp_path, monkeypatch, images, error, flags
):
    monkeypatch.setenv(ENV, "1")
    wire = VisionWire()
    use_vision(wire, tmp_path)
    rpc = Ordinary(tmp_path, *BASE, *flags)
    try:
        for kind in ("prompt", "steer", "follow_up"):
            command = {"id": kind, "type": kind, "message": "x", "images": images}
            assert ask(rpc, command)["error"] == error
        state = ask(rpc, {"id": "s", "type": "get_state"})["data"]
        assert state["messageCount"] == 0 and state["pendingMessageCount"] == 0
        # An empty list is no image.
        empty = {"id": "e", "type": "prompt", "message": "plain", "images": []}
        assert ask(rpc, empty)["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
    finally:
        assert rpc.close() == 0
    (call,) = wire.calls
    assert last_user(call) == [{"type": "text", "text": "plain"}]


def test_block_images_sends_the_placeholder_and_stores_the_images(
    tmp_path, monkeypatch
):
    monkeypatch.setenv(ENV, "1")
    wire = VisionWire()
    use_vision(wire, tmp_path, block_images=True)
    rpc = Ordinary(tmp_path, *BASE)
    try:
        prompt = {
            "id": "p",
            "type": "prompt",
            "message": "look",
            "images": [image(PNG)],
        }
        assert ask(rpc, prompt)["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
        assert ask(rpc, {"id": "q", "type": "prompt", "message": "again"})["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
    finally:
        assert rpc.close() == 0
    first, second = wire.calls
    blocked = [text(f"look\n{BLOCKED_IMAGE_PLACEHOLDER}")]
    for call in (first, second):
        assert PNG not in json.dumps(call)
    assert sent_users(first) == [blocked]
    # Every later history blocks the stored image again.
    assert sent_users(second) == [blocked, [text("again")]]
    assert user_messages(messages) == [
        [{"type": "text", "text": "look"}, image(PNG)],
        [{"type": "text", "text": "again"}],
    ]


TEXT_ONLY = NativeModelSpec(
    "anthropic", "claude-test", "Test", "anthropic-messages", input=("text",)
)


@pytest.mark.parametrize("flags", [(), ("--no-session",)])
def test_a_model_without_image_input_gets_the_placeholder(tmp_path, monkeypatch, flags):
    """Pi ``downgradeUnsupportedImages``: a model whose catalog row takes no
    image gets one placeholder line per user message instead of its images,
    in every request; the stored message keeps them (DE44o)."""
    monkeypatch.setenv(ENV, "1")
    wire = VisionWire()
    use_vision(wire, tmp_path, spec=TEXT_ONLY)
    rpc = Ordinary(tmp_path, *BASE, *flags)
    try:
        prompt = {"id": "p", "type": "prompt", "message": "look", "images": IMAGES}
        assert ask(rpc, prompt)["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
        assert ask(rpc, {"id": "q", "type": "prompt", "message": "again"})["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
    finally:
        assert rpc.close() == 0
    omitted = [text(f"look\n{NON_VISION_USER_IMAGE_PLACEHOLDER}")]
    first, second = wire.calls
    assert sent_users(first) == [omitted]
    assert sent_users(second) == [omitted, [text("again")]]
    assert sent_images(first) == sent_images(second) == []
    assert user_messages(messages)[0] == FIRST


def test_blocked_history_carries_no_user_image():
    """With ``images.blockImages`` the request the hooks see holds no user
    image block: each user message's images become one placeholder line (Pi
    ``convertToLlmWithBlockImages`` keeps one of consecutive placeholders)."""
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import (
        AgentUserMessage,
        without_blocked_images,
    )

    assert without_blocked_images((_user("look", PNG, PNG), _user("", PNG))) == (
        AgentUserMessage(ProductContent(f"look\n{BLOCKED_IMAGE_PLACEHOLDER}")),
        AgentUserMessage(ProductContent(BLOCKED_IMAGE_PLACEHOLDER)),
    )


def test_a_model_without_images_gets_a_user_placeholder_line():
    """Pi ``downgradeUnsupportedImages`` for a user message; a message
    without images is kept as it is."""
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import (
        AgentUserMessage,
        without_unsupported_images,
    )

    plain = _user("plain")
    history = (_user("look", PNG, PNG), plain)
    downgraded = without_unsupported_images(history)
    assert downgraded == (
        AgentUserMessage(ProductContent(f"look\n{NON_VISION_USER_IMAGE_PLACEHOLDER}")),
        plain,
    )
    assert downgraded[1] is plain
    plain_history = (plain,)
    assert without_unsupported_images(plain_history) is plain_history


def _user(text, *datas):
    from pipy_harness.native.agent.content import ImageContent, ProductContent
    from pipy_harness.native.agent.messages import AgentUserMessage

    blocks = tuple(ImageContent(d, "image/png") for d in datas)
    return AgentUserMessage(ProductContent(text), blocks)


def test_an_overlong_text_with_images_refuses_as_without(tmp_path, monkeypatch):
    """Review round 1: the same refusal with and without images."""
    monkeypatch.setenv(ENV, "1")
    wire = VisionWire()
    use_vision(wire, tmp_path)
    rpc = Ordinary(tmp_path, *BASE, "--no-session")
    long = "x" * (256 * 1024 + 1)
    try:
        for images in ([], [image(PNG)]):
            command = {"id": "p", "type": "prompt", "message": long, "images": images}
            assert ask(rpc, command)["error"] == "invalid_request"
    finally:
        assert rpc.close() == 0
    assert wire.calls == []


def test_inspection_and_reports_carry_no_image_data(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(ENV, "1")
    wire = VisionWire()
    use_vision(wire, tmp_path)
    rpc = Ordinary(tmp_path, *BASE)
    try:
        prompt = {
            "id": "p",
            "type": "prompt",
            "message": "look",
            "images": [image(PNG)],
        }
        assert ask(rpc, prompt)["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
    finally:
        assert rpc.close() == 0
    (store,) = stores(tmp_path)
    capsys.readouterr()
    assert cli.main(["durable", "inspect", "--store", str(store)]) == 0
    assert (
        cli.main(["durable", "inspect", "--store", str(store), "--format", "json"]) == 0
    )
    shown = capsys.readouterr()
    reports = rpc.errors.read_text()
    for private in (PNG, PNG.encode().hex(), PNG_BYTES.hex()):
        assert private not in shown.out + shown.err + reports


# -- SIGKILL between admission and the provider call ----------------------------


IMAGES = [image(PNG), image(JPEG, "image/jpeg")]


def killed_image_prompt(root: Path, cut: str) -> None:
    """A child: an image prompt on a new store, SIGKILLed on ``cut`` side of
    its admission commit (before any provider call)."""
    isolate(root)
    os.environ[ENV] = "1"
    wire = VisionWire()
    use_vision(wire, root)

    def stop(db):
        if db.execute("SELECT COUNT(*) FROM submissions").fetchone()[0] != 1:
            return
        os.kill(os.getpid(), signal.SIGKILL)
        threading.Event().wait(10)
        raise AssertionError("SIGKILL was not delivered")

    setattr(sqlite, "_" + cut + "_commit", stop)
    r, w = os.pipe()
    line = {"id": "A", "type": "prompt", "message": "look", "images": IMAGES}
    os.write(w, (json.dumps(line) + "\n").encode())
    with (
        (root / "killed.jsonl").open("wb") as output,
        (root / "killed.err").open("w") as errors,
    ):
        rpc_durable.run_if_durable(
            parse(root, *BASE),
            None,
            stdin=os.fdopen(r, "r"),
            stdout_buffer=output,
            error_stream=errors,
        )
    raise AssertionError("required kill barrier absent")


@pytest.mark.parametrize("cut", ["before", "after"])
def test_an_image_prompt_killed_at_its_admission_sends_the_images_once(
    tmp_path, monkeypatch, cut
):
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);"
            "from test_ordinary_rpc_images import killed_image_prompt;"
            "killed_image_prompt(Path(sys.argv[2]),sys.argv[3])",
            SUPPORT,
            str(tmp_path),
            cut,
        ],
        timeout=60,
        check=False,
        env=dict(os.environ),
    )
    assert child.returncode == -signal.SIGKILL
    assert (tmp_path / "killed.jsonl").read_bytes() == b""
    (store,) = stores(tmp_path)
    monkeypatch.setenv(ENV, "0")
    wire = VisionWire()
    use_vision(wire, tmp_path)
    rpc = Ordinary(tmp_path, *BASE, "-c")
    try:
        resent = {"id": "A", "type": "prompt", "message": "look", "images": IMAGES}
        assert ask(rpc, resent)["data"] == {"disposition": "started"}
        rpc.until(lambda r: r.get("type") == "agent_end")
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
    finally:
        assert rpc.close() == 0
    assert user_messages(messages) == [FIRST]
    (call,) = wire.calls
    assert last_user(call) == [
        {"type": "text", "text": "look"},
        sent_image(PNG, "image/png"),
        sent_image(JPEG, "image/jpeg"),
    ]
    # A third process runs nothing.
    again = Ordinary(tmp_path, *BASE, "--session", str(store))
    try:
        again.until(lambda r: r.get("type") == "agent_end")
    finally:
        assert again.close() == 0
    assert len(wire.calls) == 1
