"""DE38b6: recovery cuts, call details and the generated-image note of
the two paid ``models`` globals through the real guest.

Pi durable 1.5.0 (pin ``f9a26365``) ``src/codemode/codemode.ts``
(``callTool``, ``countImages``, ``finishRow``, ``earlier``, ``release``)
and ``src/codemode/output.ts`` (``formatResult``'s unshown-image note):

- A paid call cut at each step of its way (before the issued count that
  gates its launch, inside its provider request, after its child's
  receipt before the script got it, after the journal entry, after the
  script's stored outcome) is resumed with one child under its key, one
  provider request in all, its charge once and, for an unsafe child cut
  inside its request, a committed interrupted result that is never sent
  again. A second cut and resume changes none of it.
- A rerun whose call at a historical key is another operation, has other
  arguments or sits at another id diverges before any new effect.
- A provider-declared failure resolves with its value and gives an error
  row; a validation failure rejects and sends nothing.
- ``models.generate_images`` images the script did not show give Pi's note
  with their exact count, once; any image the script shows, also one of
  its own, suppresses it; the count of a replayed call is its own result's
  (a declared difference: Pi counts only the calls an attempt ran).

Memory and SQLite in process; crash cuts on Memory as a copy of the
committed state taken at the cut, and on SQLite as a SIGKILLed host
process and a reopen. See
``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38b6).
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from test_de38b5_model_children import (
    IMAGE_USAGE,
    PNG,
    PRELUDE,
    Paid,
    ledger,
    paid_children,
    paid_host,
    paid_registry,
    rows_of,
)
from test_durable_codemode_models import session_on_fixture
from test_durable_codemode_replay import backend_fixture, output_of, store_texts
from test_durable_codemode_tool import (
    TESTS_DIR,
    codemode_result,
    needs_runtime,
    nested_keys,
    tool_rows,
)
from test_durable_tool_search import DONE, Host, call, entries, tool_results
from test_tool_boundaries import isolated

from pipy_harness.native.durable import codemode_journal, tool_nested
from pipy_harness.native.durable.codemode_docs import RUN_DOC
from pipy_harness.native.durable.codemode_journal import DIVERGED
from pipy_harness.native.durable.codemode_model_tools import (
    CLASSIFY_TOOL,
    GENERATE_IMAGES_TOOL,
    count_images,
)
from pipy_harness.native.durable.codemode_tool import CODEMODE_TOOL_NAME
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

__all__ = ["backend_fixture", "session_on_fixture"]

WAIT = 60
# The paid call of the cut script: after the two catalog reads of PRELUDE.
PAID_ID = 3
INTERRUPTED = "Tool execution interrupted; result is uncertain."


def note(count: int) -> str:
    """Pi ``formatResult``'s note, as ``output.ts`` words it."""
    plural = "" if count == 1 else "s"
    return (
        f"Note: models.generateImages() returned {count} image{plural} that "
        "the script did not show. Show each image block of result.output with "
        "image(block)."
    )


class Painter(Paid):
    """:class:`Paid` whose image requests answer as many images as the
    prompt's first word says (``"3 cats"``: three), with the stop reason
    its second word names (``"2 error"``: two images and a declared
    failure); every request is logged to ``log`` when given."""

    def __init__(self, log: Path | None = None, *, gated: bool = False) -> None:
        super().__init__(None, gated=gated)
        self.log = log
        self.at_request: Callable[[str], None] | None = None

    def _run(self, tag: str, model: Any, options: Any) -> None:
        if self.log is not None:
            with open(self.log, "a") as out:
                out.write(tag + "\n")
        hook = self.at_request
        if hook is not None:
            hook(tag)
        super()._run(tag, model, options)

    def generate_images(self, model: Any, context: Any, options: Any) -> Any:
        prompt = context["input"][0]["text"]
        self._run(prompt, model, options)
        words = prompt.split()
        count = int(words[0]) if words and words[0].isdigit() else 1
        reason = words[1] if words[1:2] in (["error"], ["aborted"]) else "stop"
        value: dict[str, Any] = {
            "api": model.api,
            "provider": model.provider_name,
            "model": model.model_id,
            "output": [{"type": "image", "data": PNG, "mimeType": "image/png"}] * count
            + [{"type": "text", "text": "a caption"}],
            "usage": IMAGE_USAGE,
            "stopReason": reason,
            "timestamp": 0,
        }
        if reason != "stop":
            value["errorMessage"] = f"declared {reason}"
        return value


def local_env(session: Session, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A local execution environment, its temp dirs under the test's, so
    shown images and a spilled output are saved (DE37)."""
    temp = root / "tmp"
    temp.mkdir(exist_ok=True)
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    session._cache.env = lambda _target: LocalExecutionEnv(cwd=str(root))


def logged(path: Path) -> list[str]:
    return path.read_text().splitlines() if path.exists() else []


# -- Pi's countImages -----------------------------------------------------------------


def test_count_images_is_pis():
    """Pi ``countImages``: the ``type: "image"`` items of an ``output``
    list; anything else counts nothing."""
    image = {"type": "image", "data": PNG, "mimeType": "image/png"}
    assert count_images({"output": [image, {"type": "text"}, image, None, 3]}) == 2
    assert count_images({"output": []}) == 0
    for other in (None, [], "x", {"output": {"type": "image"}}, {"images": [image]}):
        assert count_images(other) == 0


# -- details and the note through the guest ---------------------------------------------

DETAILS = (
    PRELUDE
    + """
failed = models.classify(judge, ask(1, fail=True))
declared = models.generate_images(painter, paint("1 error"))
rejected = []
for bad in ((judge, {"prompt": "x"}), ({"provider": "acme", "id": "none"}, ask(2)),
            (painter, {"input": []})):
    try:
        models.classify(*bad) if bad[0] is not painter else (
            models.generate_images(*bad))
        rejected.append("no error")
    except ValueError as raised:
        rejected.append(str(raised).split("\\n")[0])
text([failed["stopReason"], failed["errorMessage"], declared["stopReason"],
      declared["errorMessage"], len(declared["output"]), rejected])
"""
)


@needs_runtime
def test_declared_failures_resolve_with_error_rows_and_refusals_reject(
    session_on, tmp_path
):
    """Pi "resolves a model call that failed with its result" for both
    operations: a non-stop result resolves with its whole value and gives
    an error row with its message; a context or model the call refuses
    rejects, gives an error row and sends nothing. Both charges once."""
    paid = Painter()
    host = paid_host(session_on, tmp_path, DETAILS, paid)
    cid = host.create()
    host.submit(cid)
    result = codemode_result(session_on, cid)
    assert not result.is_error, result.content.value
    body = output_of(result)
    out = json.loads(body.split("\n")[0])
    assert out[:5] == ["error", "quota exceeded", "error", "declared error", 2]
    assert out[5][0].startswith("models.classify() context.state must be an object")
    assert "none" in out[5][1] and out[5][1] != "no error"
    assert out[5][2].startswith("models.generate_images()")
    # Only the two valid calls reached the provider.
    assert paid.started == ["1", "1 error"]
    rows = rows_of(result)
    assert [(r["name"], r["status"]) for r in rows] == [
        ("models.classify", "error"),
        ("models.generate_images", "error"),
        ("models.classify", "error"),
        ("models.classify", "error"),
        ("models.generate_images", "error"),
    ]
    # Pi ``finishRow``: a call that resolved with its value has the error
    # diagnostics as its row's error, here none (never the hidden name).
    assert "error" not in rows[0] and "error" not in rows[1]
    assert rows[2]["error"].startswith("models.classify() context.state")
    # The declared failure's image was never shown: it is noted.
    assert body.count("Note: models.generateImages()") == 1
    assert note(1) in body
    assert len(paid_children(session_on)) == 5
    tools_ledger = ledger(session_on, cid)
    assert tools_ledger[GENERATE_IMAGES_TOOL] == IMAGE_USAGE
    # The classifier's declared failure reported no usage: nothing charged.
    assert CLASSIFY_TOOL not in tools_ledger


IMAGES = (
    PRELUDE
    + """
results = [models.generate_images(painter, paint(f"{n} shot")) for n in COUNTS]
if SHOW == "one":
    image(results[-1]["output"][1])
elif SHOW == "unrelated":
    image("data:image/png;base64," + PNG)
text(TEXT)
"""
)


def images_script(counts: list[int], show: str, body: str = "'done'", tokens=None):
    code = (
        IMAGES.replace("COUNTS", repr(counts))
        .replace("SHOW", repr(show))
        .replace("PNG", repr(PNG))
        .replace("TEXT", body)
    )
    if tokens is not None:
        code = f'// @options: {{"max_output_tokens": {tokens}}}\n' + code
    return code


@needs_runtime
@pytest.mark.parametrize(
    ("counts", "show", "expected"),
    [
        ([0], "none", None),
        ([1], "none", 1),
        ([2, 1], "none", 3),
        ([2, 0, 3], "none", 5),
        ([3], "one", None),
        ([2], "unrelated", None),
        ([], "unrelated", None),
    ],
    ids=["zero", "one", "many", "many-calls", "one-of-many-shown", "unrelated", "own"],
)
def test_the_unshown_image_note_counts_every_generated_image_once(
    session_on, tmp_path, monkeypatch, counts, show, expected
):
    """Pi ``countImages`` and ``formatResult``: the note with the exact
    count of the images every ``generate_images`` call returned, once,
    when the script showed none; any shown image, one of the generated
    ones or one of its own, suppresses it. A shown image keeps DE37's
    saved-path label before its block."""
    paid = Painter()
    host = paid_host(session_on, tmp_path, images_script(counts, show), paid)
    local_env(session_on, tmp_path, monkeypatch)
    cid = host.create()
    host.submit(cid)
    result = codemode_result(session_on, cid)
    assert not result.is_error, result.content.value
    text = result.content.value
    assert text.count("Note: models.generateImages()") == (expected is not None)
    if expected is not None:
        assert note(expected) in text
        assert output_of(result) == "done\n" + note(expected)
    shown = show != "none"
    blocks = stored_blocks(result)
    if shown:
        # DE37: the header, the saved image's label, its block, the text.
        assert [b["type"] for b in blocks] == ["text", "text", "image", "text"]
        assert blocks[2] == {"type": "image", "data": PNG, "mimeType": "image/png"}
        label = blocks[1]["text"]
        # The saved copy's path, in the local environment's temp dir.
        assert label.startswith("[Image saved to ") and label.endswith(
            "/image-1.png (image/png, 70 bytes)]"
        ), label
        saved = Path(label.removeprefix("[Image saved to ").split(" (", 1)[0])
        assert saved.resolve().is_relative_to((tmp_path / "tmp").resolve())
        assert saved.read_bytes()[:4] == b"\x89PNG"
    else:
        assert blocks == [{"type": "text", "text": text}]
    assert paid.started == [f"{n} shot" for n in counts]


@needs_runtime
def test_the_note_is_kept_before_the_cut_of_a_long_output(
    session_on, tmp_path, monkeypatch
):
    """Pi adds the note before the truncation: a long unshown-image output
    is cut to its head and tail, the note at its end stays in the tail
    once, and the whole text with the note once is spilled to DE37's file."""
    code = images_script([2], "none", '"x" * 6000', tokens=100)
    paid = Painter()
    host = paid_host(session_on, tmp_path, code, paid)
    local_env(session_on, tmp_path, monkeypatch)
    cid = host.create()
    host.submit(cid)
    result = codemode_result(session_on, cid)
    text = result.content.value
    assert "Warning: truncated output" in text
    assert text.count("Note: models.generateImages()") == 1
    assert note(2) in text
    full = Path(rows_detail(result)["fullOutputPath"]).read_text()
    assert full.count(note(2)) == 1 and full.endswith(note(2))


def stored_blocks(result: Any) -> list[dict[str, Any]]:
    """The tool result's content blocks as the conversation holds them (a
    result without an image is its text alone)."""
    if not result.blocks:
        return [{"type": "text", "text": result.content.value}]
    return [
        {"type": "image", "data": b.data, "mimeType": b.mime_type}
        if hasattr(b, "data")
        else {"type": "text", "text": b.text}
        for b in result.blocks
    ]


def rows_detail(result: Any) -> dict[str, Any]:
    return dict(json.loads(json.dumps(result.details)))


# -- the crash cuts -------------------------------------------------------------------

CUT = (
    PRELUDE
    + """
def run(make):
    try:
        made = make()
        images = [b for b in made.get("output", []) if b["type"] == "image"]
        return [made["stopReason"], len(images)]
    except ValueError as raised:
        return "raised: " + str(raised)

if load("extra"):
    models.get_models_of_type("image")
if load("op") == "paint":
    got = run(lambda: models.generate_images(painter, paint(load("tag"))))
else:
    got = run(lambda: models.classify(judge, ask(load("tag"))))
store("painted", got)
text(got)
"""
)
# The next codemode call of the conversation reads what the cut call
# stored (DE37's pending writes, applied by its receipt).
READ = 'text(["read", load("painted")])'

STORE = {"op": "paint", "tag": "1 shot", "extra": False}
CUTS = ("gate", "accepted", "receipt", "journal", "result")


class Cutter:
    """Arms one cut: ``act()`` runs once when the cut is reached (a SIGKILL
    of the host, or a copy of the committed state that then goes on)."""

    def __init__(self, cut: str, act: Callable[[], None]) -> None:
        self.cut = cut
        self.act = act
        self.done = False
        self.lock = threading.Lock()

    def reach(self, where: str) -> None:
        with self.lock:
            if self.done or where != self.cut:
                return
            self.done = True
        self.act()

    def install(self, paid: Painter) -> None:
        """Hook every cut point; restored by the caller's monkeypatch or
        process end."""

        def observe(event: str, value: Any) -> None:
            if event == "call" and value.name == GENERATE_IMAGES_TOOL:
                # The call is heard, its count not committed: nothing
                # gates it through yet.
                self.reach("gate")
            elif event == "journal" and any(
                entry["id"] == PAID_ID for entry in value["entries"]
            ):
                self.reach("journal")
            elif event == "result" and any(
                row["name"] == "models.generate_images"
                for row in value["details"]["calls"]
            ):
                # The cut call's stored outcome (not the reading call's).
                self.reach("result")

        codemode_journal._observe = observe
        paid.at_request = lambda _tag: self.reach("accepted")
        real = tool_nested.DurableNestedCalls.execute

        def execute(nested: Any, name: str, *args: Any, **kwargs: Any) -> Any:
            result = real(nested, name, *args, **kwargs)
            if name == GENERATE_IMAGES_TOOL and not kwargs.get("reattach"):
                # The child settled (its receipt and result are committed);
                # the script has not got it yet.
                self.reach("receipt")
            return result

        tool_nested.DurableNestedCalls.execute = execute  # type: ignore[method-assign]


def start_with(store: dict[str, Any]) -> Callable[..., Any]:
    """``_start_of`` with the start's ``store`` (DE37), as the replay
    tests pin it: the first attempt pins it, a rerun reads it back."""
    real = codemode_journal._start_of

    def start_of(*args: Any, **kwargs: Any) -> dict[str, Any]:
        start = real(*args, **kwargs)
        start["store"] = {**start["store"], **store_texts(store)}
        return start

    return start_of


def die() -> None:
    os.kill(os.getpid(), signal.SIGKILL)
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")


def host_main(root: Path, phase: str, cut: str) -> None:
    """The host process a test kills: ``first`` submits the cut script and
    dies at ``cut``; ``again`` reopens the session and dies once the
    script's outcome is committed again (or ends, when nothing is left to
    decide)."""
    codemode_journal._start_of = start_with(STORE)
    paid = Painter(root / "paid.runs")
    Cutter(cut if phase == "first" else "result", die).install(paid)
    if phase == "first":
        session = Session(
            open_sqlite_storage(str(root / "session.sqlite"), mode="create")
        )
        host = cut_host(session, root, paid)
        host.submit(host.create())
        raise AssertionError("the cut was not reached")
    finish(
        Session(open_sqlite_storage(str(root / "session.sqlite"), mode="open")),
        root,
        paid,
    )


CHILD = r"""
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]).parent))
from test_de38b6_model_recovery import host_main
host_main(Path(sys.argv[2]), sys.argv[3], sys.argv[4])
"""


def cut_host(session: Session, root: Path, paid: Painter) -> Host:
    """The conversation: the cut call, then a call reading its store."""
    return Host(
        session,
        root,
        [
            call(CODEMODE_TOOL_NAME, {"code": CUT}, "cut"),
            call(CODEMODE_TOOL_NAME, {"code": READ}, "read"),
            DONE,
        ],
        paid_registry(root, paid),
    )


def codemode_results(session: Session, cid: int) -> list[Any]:
    return [r for r in tool_results(entries(session, cid)) if r.tool_name == "codemode"]


def in_child(root: Path, phase: str, cut: str, *, killed: bool = True) -> None:
    child = subprocess.run(
        [sys.executable, "-c", CHILD, str(TESTS_DIR), str(root), phase, cut],
        timeout=120,
        capture_output=True,
        text=True,
        check=False,
    )
    expected = -signal.SIGKILL if killed else 0
    assert child.returncode == expected, child.stderr[-4000:]
    with closing(sqlite3.connect(root / "session.sqlite")) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def finish(session: Session, root: Path, paid: Painter) -> dict[str, Any]:
    """Reopen: recover the generation and wait for its end; the codemode
    result, the ledger and the paid children it left."""
    try:
        host = cut_host(session, root, paid)
        scheduler = host.open()
        generation = next(
            r for r in scheduler.inspect() if r.to_tree()["kind"] == "pi.generation"
        )
        record = asyncio.run(
            asyncio.wait_for(scheduler.await_task(generation.id), WAIT)
        )
        tree: dict[str, Any] = record.to_tree()
        assert tree["state"]["outcome"]["status"] == "completed", tree
        cid = tree["conversationId"]
        result, read = codemode_results(session, cid)
        return {
            "result": result,
            "read": json.loads(output_of(read)),
            "ledger": ledger(session, cid),
            "children": paid_children(session),
            "keys": nested_keys(session),
        }
    finally:
        session.close(timeout=10)


def copied(storage: MemoryStorage) -> MemoryStorage:
    """The committed state of ``storage`` now, as a reopen finds it."""
    fresh = MemoryStorage()
    with storage._lock:
        fresh._state = storage._state.detached()
    return fresh


class MemoryCuts:
    """Crash cuts on Memory: at each cut the committed state is copied
    and the run goes on; the copy is the reopened session."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = root
        self.monkeypatch = monkeypatch
        self.copies: list[MemoryStorage] = []
        # The provider's requests when each copy was taken.
        self.requests: list[list[str]] = []
        monkeypatch.setattr(codemode_journal, "_start_of", start_with(STORE))

    def arm(self, cut: str, paid: Painter, storage: MemoryStorage) -> Cutter:
        log = paid.log
        assert log is not None

        def act() -> None:
            self.copies.append(copied(storage))
            self.requests.append(logged(log))

        self.monkeypatch.setattr(codemode_journal, "_observe", None)
        self.monkeypatch.setattr(
            tool_nested.DurableNestedCalls,
            "execute",
            tool_nested.DurableNestedCalls.execute,
        )
        cutter = Cutter(cut, act)
        cutter.install(paid)
        return cutter

    def first(self, cut: str, log: Path) -> MemoryStorage:
        storage = MemoryStorage()
        paid = Painter(log)
        cutter = self.arm(cut, paid, storage)
        session = Session(storage)
        try:
            host = cut_host(session, self.root, paid)
            host.submit(host.create())
        finally:
            session.close(timeout=10)
        assert cutter.done, f"the cut {cut} was not reached"
        return self.copies[-1]

    def again(self, cut: str, storage: MemoryStorage, log: Path) -> MemoryStorage:
        """The second reopen, cut again at the cut call's stored outcome;
        after a ``result`` cut that outcome is reused, never decided again,
        so the run ends uncut."""
        paid = Painter(log)
        cutter = self.arm("result", paid, storage)
        finish(Session(storage), self.root, paid)
        assert cutter.done == (cut != "result")
        if cutter.done:
            assert self.requests[-1] == logged(log)
            return self.copies[-1]
        return copied(storage)


def edit_store(session: Session, store: dict[str, Any]) -> None:
    """Change the pinned start's ``store`` of the codemode call, as another
    script would read it on the rerun."""
    task = min(
        int(row["id"])
        for row in tool_rows(session)
        if row["input"].get("kind") != "nested"
    )

    def change(tx: Any) -> None:
        run = tx.doc(RUN_DOC, task_id=task)
        run["start"]["store"] = store_texts(store)

    session.commit(change)


def expected_outcome(cut: str, found: dict[str, Any]) -> None:
    """One child under ``c3``; an unsafe child cut inside its request is
    interrupted, its error the script's and its row's, no charge; any
    other cut resolves with the one image, noted once, charged once."""
    result = found["result"]
    assert not result.is_error, result.content.value
    assert [c["input"]["key"] for c in found["children"]] == [f"c{PAID_ID}"]
    rows = rows_of(result)
    assert [r["name"] for r in rows] == ["models.generate_images"]
    text = result.content.value
    if cut == "accepted":
        got = output_of(result)
        # The committed uncertain result of an unsafe child (never sent
        # again), a Harness error the script's call raises.
        assert got == "raised: " + INTERRUPTED, got
        assert rows[0]["status"] == "error"
        assert rows[0]["error"] == got.removeprefix("raised: ")
        assert "Note: models.generateImages()" not in text
        (child,) = found["children"]
        assert child["state"]["outcome"]["status"] == "failed", child
        assert child["state"]["outcome"]["error"]["message"] == INTERRUPTED
        assert found["ledger"] == {}
        assert found["read"] == ["read", got]
        return
    assert output_of(result) == '["stop", 1]\n' + note(1)
    # The store write of the decided outcome, applied by its receipt.
    assert found["read"] == ["read", ["stop", 1]]
    assert text.count("Note: models.generateImages()") == 1
    assert rows[0]["status"] == "ok"
    assert found["ledger"] == {GENERATE_IMAGES_TOOL: IMAGE_USAGE}


def before_cut(cut: str, session: Session, runs: list[str]) -> None:
    """What the cut left: nothing at all before the gate, one request
    from every later cut."""
    if cut == "gate":
        assert runs == [] and nested_keys(session) == []
    else:
        assert runs == ["1 shot"] and nested_keys(session) == [f"c{PAID_ID}"]


@needs_runtime
@pytest.mark.parametrize("cut", CUTS)
def test_a_memory_cut_resumes_with_one_child_one_request_one_charge(
    tmp_path, monkeypatch, cut
):
    """Each cut on Memory, resumed twice (the second time cut again after
    the stored outcome): one child under its key, one provider request in
    all, the outcome the first decision made, charged once."""
    isolated(monkeypatch, tmp_path)
    cuts = MemoryCuts(tmp_path, monkeypatch)
    first = cuts.first(cut, tmp_path / "first.runs")
    # The requests sent when the state was copied, not after.
    at_cut = cuts.requests[0]
    inspect = Session(copied(first))
    try:
        before_cut(cut, inspect, at_cut)
    finally:
        inspect.close(timeout=10)
    second = cuts.again(cut, first, tmp_path / "again.runs")
    found = finish(Session(second), tmp_path, Painter(tmp_path / "last.runs"))
    expected_outcome(cut, found)
    resumed = logged(tmp_path / "again.runs") + logged(tmp_path / "last.runs")
    assert at_cut + resumed == ["1 shot"]


@needs_runtime
@pytest.mark.parametrize("cut", CUTS)
def test_a_sigkill_cut_resumes_with_one_child_one_request_one_charge(
    tmp_path, monkeypatch, cut
):
    """Each cut as a SIGKILLed host and a reopened SQLite, resumed by a
    second host killed again after the stored outcome, then by a third:
    one child, one request in all, the reused outcome, one charge."""
    isolated(monkeypatch, tmp_path)
    in_child(tmp_path, "first", cut)
    runs = logged(tmp_path / "paid.runs")
    inspect = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")
    )
    try:
        before_cut(cut, inspect, runs)
    finally:
        inspect.close(timeout=10)
    # Killed again at the stored outcome; after a ``result`` cut that
    # outcome is reused, never decided again, so the host ends normally.
    in_child(tmp_path, "again", cut, killed=cut != "result")
    monkeypatch.setattr(codemode_journal, "_start_of", start_with(STORE))
    found = finish(
        Session(open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")),
        tmp_path,
        Painter(tmp_path / "paid.runs"),
    )
    expected_outcome(cut, found)
    assert logged(tmp_path / "paid.runs") == ["1 shot"]


MISMATCHES = {
    # Another operation at the key.
    "name": (
        {"op": "ask", "tag": 1, "extra": False},
        f"call {PAID_ID} is tools.{CLASSIFY_TOOL}(",
    ),
    # The same operation with another context.
    "context": (
        {"op": "paint", "tag": "2 shot", "extra": False},
        f"call {PAID_ID} is tools.{GENERATE_IMAGES_TOOL}(",
    ),
    # Another call at the key's id.
    "key": (
        {"op": "paint", "tag": "1 shot", "extra": True},
        f'call {PAID_ID} is models.get_models_of_type("image"), but was '
        f"tools.{GENERATE_IMAGES_TOOL}(",
    ),
}


def expected_divergence(found: dict[str, Any], start: str) -> None:
    result = found["result"]
    text = result.content.value
    assert text.startswith(DIVERGED + start), text
    assert [c["input"]["key"] for c in found["children"]] == [f"c{PAID_ID}"]
    assert found["keys"] == [f"c{PAID_ID}"]
    # The settled child's charge, nothing new; nothing stored.
    assert found["ledger"] == {GENERATE_IMAGES_TOOL: IMAGE_USAGE}
    assert found["read"] == ["read", None]


@needs_runtime
@pytest.mark.parametrize("what", sorted(MISMATCHES))
def test_a_historical_mismatch_admits_no_fresh_effect_on_memory(
    tmp_path, monkeypatch, what
):
    """Cut after the child's receipt, before the script got it; the rerun
    makes another call at the key: it diverges, no new child, no request."""
    isolated(monkeypatch, tmp_path)
    store, start = MISMATCHES[what]
    cuts = MemoryCuts(tmp_path, monkeypatch)
    first = cuts.first("receipt", tmp_path / "first.runs")
    session = Session(first)
    edit_store(session, store)
    found = finish(session, tmp_path, Painter(tmp_path / "after.runs"))
    expected_divergence(found, start)
    assert logged(tmp_path / "after.runs") == []


@needs_runtime
@pytest.mark.parametrize("what", sorted(MISMATCHES))
def test_a_historical_mismatch_admits_no_fresh_effect_after_a_sigkill(
    tmp_path, monkeypatch, what
):
    isolated(monkeypatch, tmp_path)
    store, start = MISMATCHES[what]
    in_child(tmp_path, "first", "receipt")
    assert logged(tmp_path / "paid.runs") == ["1 shot"]
    session = Session(
        open_sqlite_storage(str(tmp_path / "session.sqlite"), mode="open")
    )
    edit_store(session, store)
    found = finish(session, tmp_path, Painter(tmp_path / "paid.runs"))
    expected_divergence(found, start)
    assert logged(tmp_path / "paid.runs") == ["1 shot"]
