"""DE44t: ``@path`` and ``@image:`` references on the ordinary durable routes.

An input's ``@path`` references resolve as the ordinary loop resolves them
(``resolve_file_references``, the same diagnostics for a missing or
unreadable file). The session stores the typed text; every request of the
run the input is placed in sends the text with its bounded excerpts instead,
as the ordinary loop rewrites its accepted message for every request of the
turn. The excerpt text is a private record of the submission
(``pipy.reference``), written in the admission's commit, so a recovery after
SIGKILL, a retried request and a reopened store send the same request; a
later run sends the typed text, as the ordinary loop and Pi do. ``@image:``
images are stored user images (DE44n/o). No view, event, inspection, report
or child carries the excerpt. Memory, SQLite and reopened SQLite.
"""

from __future__ import annotations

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
    work,
)
from test_ordinary_rpc_images import (
    PNG,
    PNG_BYTES,
    VisionWire,
    image,
    sent_image,
    sent_users,
    text,
    use_vision,
    user_messages,
)

from pipy_harness import cli, rpc_durable
from pipy_harness.native.durable import sqlite
from pipy_harness.native.file_references import resolve_file_references
from pipy_harness.native.image_attachment import resolve_image_attachments

SUPPORT = str(Path(__file__).parent)
SECRET = "private-notes-7f3a"
PROMPT = "read @notes.txt please"


def overlay(root: Path, prompt: str) -> str:
    """The text the ordinary loop sends for ``prompt`` (its accepted turn's
    provider input, ``CodingAcceptedInputPreparer``)."""
    return resolve_file_references(prompt, workspace_root=work(root)).augmented_prompt(
        prompt
    )


def diagnostics(root: Path, prompt: str) -> list[str]:
    """The ordinary loop's diagnostic lines for ``prompt``'s references."""
    files = resolve_file_references(prompt, workspace_root=work(root))
    images = resolve_image_attachments(prompt, workspace_root=work(root))
    return [*files.diagnostics(), *images.diagnostics()]


def notes(root: Path, value: str = SECRET) -> None:
    (work(root) / "notes.txt").write_text(value + "\n")


def no_secret(*values: object) -> None:
    for value in values:
        assert SECRET not in json.dumps(value)


@pytest.mark.parametrize("flags", [(), ("--no-session",)])
def test_a_reference_rides_every_request_of_its_run_and_no_later_one(
    tmp_path, monkeypatch, flags
):
    monkeypatch.setenv(ENV, "1")
    notes(tmp_path)
    sent = overlay(tmp_path, PROMPT)
    assert SECRET in sent and sent.startswith(PROMPT)
    wire = VisionWire(tool_first=True)
    use_vision(wire, tmp_path)
    rpc = Ordinary(tmp_path, *TOOLS, *flags)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": PROMPT})["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
        assert ask(rpc, {"id": "q", "type": "prompt", "message": "again"})["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
        tree = ask(rpc, {"id": "t", "type": "get_tree"})["data"]
        entries = ask(rpc, {"id": "e", "type": "get_entries"})["data"]
        keyed = [r for r in rpc.seen if "durableKey" in r]
    finally:
        assert rpc.close() == 0
    first, tool_round, later = wire.calls
    # The run's first request and its tool round send the excerpts.
    assert sent_users(first) == [[text(sent)]]
    assert sent_users(tool_round)[0] == [text(sent)]
    # A later run sends the stored, typed text (the ordinary loop, Pi).
    assert sent_users(later)[0] == [text(PROMPT)]
    assert sent_users(later)[-1] == [text("again")]
    assert SECRET not in json.dumps(later)
    # Views and events show the typed text only.
    assert user_messages(messages)[0] == [{"type": "text", "text": PROMPT}]
    no_secret(messages, tree, entries, rpc.seen)
    assert SECRET not in rpc.errors.read_text()
    if flags:
        return
    # A reopened store replays the same rows and sends the typed text.
    monkeypatch.setenv(ENV, "0")
    again = Ordinary(tmp_path, *TOOLS, "-c")
    try:
        replay = again.until(ends(2))
        assert ask(again, {"id": "r", "type": "prompt", "message": "third"})["success"]
        again.until(lambda r: r.get("type") == "agent_end")
    finally:
        assert again.close() == 0
    assert replay == keyed
    assert sent_users(wire.calls[3])[0] == [text(PROMPT)]
    no_secret(wire.calls[3])


@pytest.mark.parametrize("flags", [(), ("--no-session",)])
def test_a_follow_up_sends_its_own_excerpt_in_the_run_it_starts(
    tmp_path, monkeypatch, flags
):
    monkeypatch.setenv(ENV, "1")
    notes(tmp_path)
    (work(tmp_path) / "b.txt").write_text("second file\n")
    later = "then @b.txt"
    wire = VisionWire()
    use_vision(wire, tmp_path)
    wire.release.clear()
    rpc = Ordinary(tmp_path, *BASE, *flags)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": PROMPT})["success"]
        assert wire.entered.wait(10)
        follow = {"id": "f", "type": "follow_up", "message": later}
        assert ask(rpc, follow)["data"]["disposition"] == "queued"
        wire.release.set()
        rpc.until(ends(2))
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
    finally:
        wire.release.set()
        assert rpc.close() == 0
    first, placed = wire.calls
    assert sent_users(first) == [[text(overlay(tmp_path, PROMPT))]]
    # The follow-up's run sends its excerpt; the earlier run's input is typed.
    assert sent_users(placed) == [[text(PROMPT)], [text(overlay(tmp_path, later))]]
    assert user_messages(messages) == [
        [{"type": "text", "text": PROMPT}],
        [{"type": "text", "text": later}],
    ]


def test_a_retried_request_sends_the_excerpt_again(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    notes(tmp_path)
    wire = VisionWire(fail_first=503)
    use_vision(wire, tmp_path)
    rpc = Ordinary(tmp_path, *BASE)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": PROMPT})["success"]
        rpc.until(ends(1))
    finally:
        assert rpc.close() == 0
    failed, retried = wire.calls
    assert sent_users(failed) == sent_users(retried)
    assert sent_users(retried) == [[text(overlay(tmp_path, PROMPT))]]


def test_missing_files_and_image_references_answer_as_the_ordinary_route(
    tmp_path, monkeypatch
):
    monkeypatch.setenv(ENV, "1")
    (work(tmp_path) / "shot.png").write_bytes(PNG_BYTES)
    prompt = "look @image:shot.png and @missing.txt"
    expected = diagnostics(tmp_path, prompt)
    assert any("missing.txt" in line for line in expected)
    wire = VisionWire()
    use_vision(wire, tmp_path)
    rpc = Ordinary(tmp_path, *BASE)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": prompt})["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
        assert ask(rpc, {"id": "q", "type": "prompt", "message": "again"})["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
    finally:
        assert rpc.close() == 0
    # No file loaded: the typed text is sent; the image is a stored user
    # image (DE44n/o) in every later history.
    stored = [{"type": "text", "text": prompt}, image(PNG)]
    assert user_messages(messages) == [stored, [{"type": "text", "text": "again"}]]
    first, second = wire.calls
    shown = [text(prompt), sent_image(PNG, "image/png")]
    assert sent_users(first) == [shown]
    assert sent_users(second) == [shown, [text("again")]]
    errors = rpc.errors.read_text()
    # The ordinary loop's lines, as it prints them.
    for line in expected:
        assert f"{line}\n" in errors and f"pipy: {line}" not in errors


def test_inspection_reports_and_children_carry_no_excerpt(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv(ENV, "1")
    notes(tmp_path)
    wire = VisionWire()
    use_vision(wire, tmp_path)
    rpc = Ordinary(tmp_path, *BASE)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": PROMPT})["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
        # A child copies the context, not the run's private record.
        assert ask(rpc, {"id": "c", "type": "clone"})["success"]
        cloned = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
        assert ask(rpc, {"id": "q", "type": "prompt", "message": "next"})["success"]
        rpc.until(lambda r: r.get("type") == "agent_end")
    finally:
        assert rpc.close() == 0
    assert user_messages(cloned)[0] == [{"type": "text", "text": PROMPT}]
    # The child's request is the parent's next request: the typed text.
    assert sent_users(wire.calls[1]) == [[text(PROMPT)], [text("next")]]
    no_secret(wire.calls[1], cloned)
    capsys.readouterr()
    both = stores(tmp_path)
    assert len(both) == 2
    for store in both:
        assert cli.main(["durable", "inspect", "--store", str(store)]) == 0
        argv = ["durable", "inspect", "--store", str(store), "--format", "json"]
        assert cli.main(argv) == 0
    shown = capsys.readouterr()
    assert SECRET not in shown.out + shown.err + rpc.errors.read_text()
    # Only the parent's private record and request checkpoint hold it.
    held = [
        any(
            SECRET.encode() in path.read_bytes()
            for path in (store, store.with_name(store.name + "-wal"))
            if path.exists()
        )
        for store in both
    ]
    assert sorted(held) == [False, True]


# -- SIGKILL around the admission ----------------------------------------------


def killed_reference_prompt(root: Path, cut: str) -> None:
    """A child: a prompt with an ``@path`` reference on a new store,
    SIGKILLed on ``cut`` side of its admission commit (before any provider
    call)."""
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
    line = {"id": "A", "type": "prompt", "message": PROMPT}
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
def test_a_reference_killed_at_its_admission_is_sent_once_as_admitted(
    tmp_path, monkeypatch, cut
):
    notes(tmp_path)
    admitted = overlay(tmp_path, PROMPT)
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);"
            "from test_ordinary_file_references import killed_reference_prompt;"
            "killed_reference_prompt(Path(sys.argv[2]),sys.argv[3])",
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
    # The file changes after the kill: a committed admission recovers what
    # it stored; an uncommitted one is admitted again and reads the file.
    notes(tmp_path, "changed after the kill")
    monkeypatch.setenv(ENV, "0")
    wire = VisionWire()
    use_vision(wire, tmp_path)
    rpc = Ordinary(tmp_path, *BASE, "-c")
    try:
        resent = {"id": "A", "type": "prompt", "message": PROMPT}
        assert ask(rpc, resent)["data"] == {"disposition": "started"}
        rpc.until(lambda r: r.get("type") == "agent_end")
        messages = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
    finally:
        assert rpc.close() == 0
    assert user_messages(messages) == [[{"type": "text", "text": PROMPT}]]
    (call,) = wire.calls
    expected = admitted if cut == "after" else overlay(tmp_path, PROMPT)
    assert sent_users(call) == [[text(expected)]]
    # A third process runs nothing.
    again = Ordinary(tmp_path, *BASE, "--session", str(store))
    try:
        again.until(lambda r: r.get("type") == "agent_end")
    finally:
        assert again.close() == 0
    assert len(wire.calls) == 1


def test_a_resent_request_keeps_its_admission_whatever_its_file_now_holds(
    tmp_path, monkeypatch
):
    """A known request ID is answered with its submission before its
    references count: the file it named appearing later cannot refuse it."""
    from pipy_harness.native.agent.messages import AgentUserMessage

    monkeypatch.setenv(ENV, "1")
    prompt = "x" * (AgentUserMessage.CONTENT_MAX_LENGTH - 100) + " @notes.txt"
    wire = VisionWire()
    use_vision(wire, tmp_path)
    rpc = Ordinary(tmp_path, *BASE)
    try:
        first = ask(rpc, {"id": "k", "type": "prompt", "message": prompt})
        assert first["success"], first
        rpc.until(lambda r: r.get("type") == "agent_end")
        # The excerpt now takes the text over the input limit.
        notes(tmp_path, "n" * 1000)
        resent = ask(rpc, {"id": "k", "type": "prompt", "message": prompt})
        assert resent["success"] and resent["data"] == {"disposition": "started"}
        fresh = ask(rpc, {"id": "n", "type": "prompt", "message": prompt})
        assert fresh["success"] is False and fresh["error"] == "invalid_request"
    finally:
        assert rpc.close() == 0
    assert len(wire.calls) == 1
