"""DE37c: Pi's output for the durable codemode call.

Pi durable 1.5.0 (pin ``f9a26365``) ``src/codemode/output.ts``
(``formatResult``) and the output parts of ``src/codemode/codemode.ts``
(``complete``, ``outputFiles``, ``outputDir``), with the output cases of
``test/codemode.test.ts`` in Python: the header and items, the cut over the
native bound (DE37 decision 9) with the whole body in ``output.txt``, the
images saved and labelled (decision 11), the output directory recorded once
and kept by a rerun (decision 10), and failed or missing writes that never
discard the result. ``format_result`` is checked on its own with a recording
writer; the durable tool on Memory and SQLite with a local environment in a
temp directory, and SIGKILL cuts with the hook blocking after the kill. See
``docs/specs/2026-12-08-durable-de37-slices.md``.
"""

from __future__ import annotations

import base64
import functools
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Any, cast

import pytest
from coding_images_support import png
from test_durable_codemode_replay import Attempts, entries_after
from test_durable_codemode_store import refusal, rig_fixture  # noqa: F401
from test_durable_codemode_tool import (
    codemode_registry,
    codemode_task,
    needs_runtime,
    runs,
)
from test_durable_tool_search import DONE, Host, call, entries, tool_results
from test_tool_boundaries import isolated

from pipy_harness.native.agent.content import ImageContent, TextContent
from pipy_harness.native.codemode.outcome import (
    CallStatus,
    ConsoleText,
    ErrorKind,
    ScriptError,
    ScriptImage,
    ScriptOutcome,
    ToolCallRecord,
)
from pipy_harness.native.durable import codemode_journal
from pipy_harness.native.durable.codemode_docs import RUN_DOC
from pipy_harness.native.durable.codemode_journal import CodemodeCallSetup
from pipy_harness.native.durable.codemode_output import (
    NO_ENV,
    UNUSABLE_DIR,
    Limits,
    Written,
    format_result,
    one_line,
    units,
    wall_time,
)
from pipy_harness.native.durable.codemode_tool import CODEMODE_TOOL_NAME
from pipy_harness.native.durable.coding_tools.extension import coding_tool
from pipy_harness.native.durable.coding_tools.read import create_read_tool
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.env.results import Err, FileError, Ok
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.registry import Extension
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.tools.truncate import truncate_tail

TESTS_DIR = Path(__file__).parent
MAX_BYTES, MAX_LINES, MAX_CHARS = 51_200, 2000, 65_536


class Recorder:
    """A writer that records each file in memory under ``/out``; names in
    ``failing`` fail with ``error``."""

    def __init__(self, failing: Any = (), error: str = "disk full") -> None:
        self.files: dict[str, str | bytes] = {}
        self.calls: list[str] = []
        self.failing, self.error = failing, error

    def __call__(self, name: str, data: str | bytes) -> Written:
        self.calls.append(name)
        if self.failing(name) if callable(self.failing) else name in self.failing:
            return Written(error=self.error)
        self.files[name] = data
        return Written(path=f"/out/{name}")


def outcome(*output: Any, error: ScriptError | None = None, calls=()) -> ScriptOutcome:
    return ScriptOutcome(error=error, output=tuple(output), calls=tuple(calls))


def formatted(result: ScriptOutcome, write: Any = None, **options: Any) -> Any:
    return format_result(
        result,
        generated_images=options.pop("generated_images", 0),
        wall_ms=options.pop("wall_ms", 1234),
        max_output_tokens=options.pop("max_output_tokens", 10_000),
        calls=result.calls,
        write=write or Recorder(),
        **options,
    )


def text_of(content: list[dict[str, Any]]) -> str:
    """The model's text: the text blocks joined by newlines (as
    ``ToolExecutionResult`` joins them)."""
    return "\n".join(block["text"] for block in content if block["type"] == "text")


def image(number: int, mime: str = "image/png") -> ScriptImage:
    return ScriptImage(base64.b64encode(b"img%05d" % number).decode(), mime)


def within_the_native_bound(content: list[dict[str, Any]]) -> str:
    text = text_of(content)
    assert len(text.encode("utf-8")) <= MAX_BYTES
    assert len(text) <= MAX_CHARS
    assert not truncate_tail(text, max_bytes=MAX_BYTES, max_lines=MAX_LINES).truncated
    return text


# -- the layout ------------------------------------------------------------------------


def test_text_items_console_lines_and_the_header():
    """Pi "lays out text items, console lines, and the returned value under
    a header" (a Python script returns no value)."""
    result = formatted(
        outcome("one", ConsoleText("printed\n"), "two", ConsoleText("more")),
        wall_ms=1250,
    )
    assert result.full_output_path is None
    assert result.content == [
        {"type": "text", "text": "Script completed\nWall time 1.3 seconds\nOutput:\n"},
        {
            "type": "text",
            "text": "==> text 1/2 <==\none\n==> text 2/2 <==\ntwo\n"
            "<console_output>\nprinted\nmore\n</console_output>",
        },
    ]


def test_a_failed_script_shows_its_error_and_the_calls_already_made():
    """Pi "reports a failed script with its error and the calls already
    made"; a timeout is a failed script (decision 12)."""
    calls = (
        ToolCallRecord("echo", CallStatus.OK),
        ToolCallRecord("hold", CallStatus.CANCELLED),
    )
    script = outcome(
        "so far",
        error=ScriptError(ErrorKind.SCRIPT, "Traceback ...\nRuntimeError: no"),
        calls=calls,
    )
    assert text_of(formatted(script, wall_ms=0).content) == (
        "Script failed\nWall time 0.0 seconds\nOutput:\n\nso far\nScript error:\n"
        "Traceback ...\nRuntimeError: no\n\nTool calls made before the failure "
        "(they are not undone): echo (ok), hold (cancelled)"
    )
    timeout = outcome(error=ScriptError(ErrorKind.TIMEOUT, "after 5 s"))
    assert text_of(formatted(timeout).content).endswith(
        "Output:\n\nScript error:\nScript timed out: after 5 s\n\nNo tool calls were made."
    )


def test_wall_time_rounds_as_javascripts_to_fixed():
    assert [wall_time(ms) for ms in (0, 1050, 1150, 1250, 61_049, -40)] == [
        "0.0",
        "1.1",
        "1.1",
        "1.3",
        "61.0",
        "-0.0",
    ]


def test_generated_images_the_script_never_showed_are_noted():
    result = formatted(outcome("x"), generated_images=2)
    assert text_of(result.content).endswith(
        "x\nNote: models.generateImages() returned 2 images that the script did "
        "not show. Show each image block of result.output with image(block)."
    )
    shown = formatted(outcome(image(1)), generated_images=1)
    assert "Note:" not in text_of(shown.content)


# -- the cut ----------------------------------------------------------------------------


def head_and_tail(text: str) -> tuple[str, str]:
    """The kept head and tail of a cut text."""
    body = text.split("\n\n", 1)[1].rsplit("\n\n[", 1)[0]
    head, rest = body.split("…", 1)
    return head, rest.split("…", 1)[1]


def test_text_past_the_budget_is_cut_with_the_whole_text_in_a_file():
    """Pi "cuts text past the token budget to its start and end, with the
    full text in a file"."""
    body = "".join(f"{n:05d}" for n in range(4000))
    write = Recorder()
    result = formatted(outcome(body), write, max_output_tokens=100)
    assert result.full_output_path == "/out/output.txt"
    assert write.files == {"output.txt": body}
    (header, cut) = result.content
    assert cut["text"].startswith(
        "Warning: truncated output (original token count: 5000)\n"
        "Total output lines: 1\n\n" + body[:200] + "…4900 tokens truncated…"
    )
    assert cut["text"].endswith(
        body[-200:] + "\n\n[Full output: /out/output.txt (read with offset/limit)]"
    )


def test_a_failed_spill_is_said_in_one_line_and_the_cut_text_is_kept():
    write = Recorder({"output.txt"}, "no room\nat all \ud800")
    result = formatted(outcome("x" * 50_000), write)
    assert result.full_output_path is None
    text = within_the_native_bound(result.content)
    assert text.endswith("\n\n[Could not save the full output: no room at all �]")
    text.encode("utf-8")


def test_text_past_the_line_budget_keeps_950_lines_at_each_end():
    body = "\n".join(str(n) for n in range(10_000))
    write = Recorder()
    result = formatted(outcome(body), write)
    head, tail = head_and_tail(result.content[1]["text"])
    assert head.split("\n") == [str(n) for n in range(950)]
    assert tail.split("\n") == [str(n) for n in range(9050, 10_000)]
    assert write.files["output.txt"] == body


CASES = {
    "ascii": "a" * 1_000_000,
    "cjk": "漢" * 1_000_000,
    "astral": "\U0001f600" * 500_000,
    "lines": "\n".join(str(n % 10) for n in range(10_000)),
}


@pytest.mark.parametrize("images", [0, 20])
@pytest.mark.parametrize("case", sorted(CASES))
def test_a_result_stays_inside_the_native_bound(case, images):
    """Pi "keeps a result inside the tool's output limits whatever
    max_output_tokens says, spilling the rest", against the native bound:
    cut once with decision 9's budgets (6 400 units or 950 lines at each
    end), the whole body in ``output.txt``, at most 16 images shown."""
    body = CASES[case]
    write = Recorder()
    shown = [image(n) for n in range(images)]
    result = formatted(outcome(body, *shown), write)
    text = within_the_native_bound(result.content)
    assert write.files["output.txt"] == body
    head, tail = head_and_tail(result.content[1]["text"].split("\n[Image")[0])
    if case == "lines":
        assert len(head.split("\n")) == len(tail.split("\n")) == 950
    else:
        assert units(head) == units(tail) == 6400
    blocks = [block for block in result.content if block["type"] == "image"]
    assert len(blocks) == min(images, 16)
    if images:
        assert text.endswith("[4 more images: 4 saved to /out, 0 could not be saved]")
        assert text.count("[Image saved to /out/image-") == 16
        assert sorted(write.files) == sorted(
            ["output.txt", *(f"image-{n}.png" for n in range(1, 21))]
        )


def test_a_small_token_budget_keeps_200_units_at_each_end_with_images():
    body = "b" * 5000
    result = formatted(outcome(body, image(1), image(2)), max_output_tokens=100)
    head, tail = head_and_tail(result.content[1]["text"].split("\n[Image")[0])
    assert (units(head), units(tail)) == (200, 200)
    assert [block["type"] for block in result.content] == [
        "text",
        "text",
        "image",
        "text",
        "image",
    ]
    within_the_native_bound(result.content)


def test_a_cut_never_splits_a_character():
    """An astral character straddling the head's end and another the
    tail's start are both cut inward."""
    body = "a" * 199 + "\U0001f600" + "b" * 1000 + "\U0001f601" + "c" * 199
    result = formatted(outcome(body), max_output_tokens=100)
    head, tail = head_and_tail(result.content[1]["text"])
    assert head == "a" * 199
    assert tail == "c" * 199
    text_of(result.content).encode("utf-8")


# -- images ------------------------------------------------------------------------------


def test_images_are_saved_and_named_next_to_the_image():
    """Pi "saves images to files and names them next to the image": shown
    twice, saved once."""
    first, second = image(1), image(2, "image/webp")
    write = Recorder()
    result = formatted(outcome("look", first, "and", second, first), write)
    assert write.calls == ["image-1.png", "image-2.webp"]
    assert write.files["image-1.png"] == b"img00001"
    label = "[Image saved to /out/image-1.png (image/png, 8 bytes)]"
    assert result.content[1:] == [
        {"type": "text", "text": "==> text 1/2 <==\nlook\n" + label},
        {"type": "image", "data": first.data, "mimeType": "image/png"},
        {
            "type": "text",
            "text": "==> text 2/2 <==\nand\n"
            "[Image saved to /out/image-2.webp (image/webp, 8 bytes)]",
        },
        {"type": "image", "data": second.data, "mimeType": "image/webp"},
        {"type": "text", "text": label},
        {"type": "image", "data": first.data, "mimeType": "image/png"},
    ]


LONG_ERROR = "cannot write\nthe file: " + "x" * 400 + "\r\n\ud800 end"


@pytest.mark.parametrize("half", [False, True])
def test_a_thousand_images_with_failing_writes_stay_inside_the_bound(half):
    failing = (lambda name: int(name[6:-4]) % 2 == 0) if half else (lambda name: True)
    write = Recorder(failing, LONG_ERROR)
    result = formatted(outcome(*(image(n) for n in range(1000))), write)
    assert result.full_output_path is None
    assert "output.txt" not in write.calls
    text = within_the_native_bound(result.content)
    labels = [line for line in text.split("\n") if line.startswith("[Image")]
    assert len(labels) == 16
    failed = [label for label in labels if "could not be saved" in label]
    assert len(failed) == (8 if half else 16)
    for label in failed:
        assert label.endswith(": " + one_line(LONG_ERROR) + "]")
        assert units(one_line(LONG_ERROR)) == 200
    more = text.split("\n")[-1]
    assert more == (
        "[984 more images: 492 saved to /out, 492 could not be saved]"
        if half
        else "[984 more images: 0 saved, 984 could not be saved]"
    )
    assert len(write.calls) == 1000


def test_an_error_in_a_fixed_part_is_one_valid_line():
    assert one_line("a\nb\tc d\x85e\ud83d") == "a b c d e�"
    cut = one_line("\U0001f600" * 150)
    assert cut == "\U0001f600" * 98 + "..." and units(cut) == 199


# -- the durable tool --------------------------------------------------------------------

CUT = 'text("x" * 60_000)\n'
# Five distinct PNG images, then a text past the budget.
PNGS = [png(n + 1, 1) for n in range(5)]
IMAGES = (
    "import base64\n"
    f"for data in {[base64.b64encode(data).decode() for data in PNGS]!r}:\n"
    '    image({"type": "image", "mimeType": "image/png", "data": data})\n'
    'text("y" * 60_000)\n'
)


@pytest.fixture(name="backend", params=["memory", "sqlite"])
def backend_fixture(request: pytest.FixtureRequest) -> str:
    return str(request.param)


def env_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Temp directories of the local environment go under the test's."""
    root = tmp_path / "tmp"
    root.mkdir(exist_ok=True)
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    return root


def open_session(backend: str, root: Path, mode: str = "create") -> Session:
    if backend == "memory":
        return Session(MemoryStorage())
    return Session(open_sqlite_storage(str(root / "session.sqlite"), mode=mode))


def output_host(session: Session, root: Path, code: str, env: Any = "local") -> Host:
    value = codemode_registry(root)
    value.install(Extension("tool:read", tools=(coding_tool(create_read_tool()),)))
    host = Host(
        session,
        root,
        [call(CODEMODE_TOOL_NAME, {"code": code}, "c1"), DONE],
        value,
    )
    if env == "local":
        session._cache.env = lambda target: LocalExecutionEnv(cwd=str(root))
    elif env is not None:
        session._cache.env = env
    return host


def run_once(backend: str, root: Path, code: str, env: Any = "local") -> Any:
    session = open_session(backend, root)
    try:
        host = output_host(session, root, code, env)
        cid = host.create()
        host.submit(cid)
        (result,) = [
            r for r in tool_results(entries(session, cid)) if r.tool_name == "codemode"
        ]
        return result
    finally:
        session.close(timeout=10)


class Observed:
    def __init__(self) -> None:
        self.events: list[tuple[str, Any]] = []

    def __call__(self, event: str, value: Any) -> None:
        self.events.append((event, value))

    def of(self, kind: str) -> list[Any]:
        return [value for event, value in self.events if event == kind]


@pytest.fixture(name="observed")
def observed_fixture(monkeypatch: pytest.MonkeyPatch) -> Observed:
    observed = Observed()
    monkeypatch.setattr(codemode_journal, "_observe", observed)
    return observed


def blocks_of(result: Any) -> tuple[Any, ...]:
    return tuple(result.blocks)


@needs_runtime
def test_the_durable_tool_stores_pis_layout_and_spills_the_cut_text(
    tmp_path, monkeypatch, backend, observed
):
    isolated(monkeypatch, tmp_path)
    temp = env_root(tmp_path, monkeypatch)
    result = run_once(backend, tmp_path, IMAGES)
    (stored,) = observed.of("result")
    assert stored["isError"] is False
    (directory,) = temp.iterdir()
    assert directory.name.startswith("pi-codemode-")
    path = stored["details"]["fullOutputPath"]
    assert path == f"{directory}/output.txt"
    assert Path(path).read_text() == "y" * 60_000
    assert sorted(p.name for p in directory.iterdir()) == [
        "image-1.png",
        "image-2.png",
        "image-3.png",
        "image-4.png",
        "image-5.png",
        "output.txt",
    ]
    assert (directory / "image-3.png").read_bytes() == PNGS[2]
    output = stored["output"]
    assert output[0]["text"].startswith("Script completed\nWall time ")
    assert [block["type"] for block in output] == ["text"] + ["text", "image"] * 5
    assert output[1]["text"].endswith(
        f"[Full output: {path} (read with offset/limit)]\n"
        f"[Image saved to {directory}/image-1.png (image/png, {len(PNGS[0])} bytes)]"
    )
    # The model's result carries the blocks; its text is within the bound.
    blocks = blocks_of(result)
    assert [type(block) for block in blocks] == [TextContent] + [
        TextContent,
        ImageContent,
    ] * 5
    assert result.content.value == text_of(output)
    within_the_native_bound(output)
    assert not result.is_error


@needs_runtime
def test_without_an_environment_the_labels_say_so_and_the_result_is_kept(
    tmp_path, monkeypatch, backend, observed
):
    isolated(monkeypatch, tmp_path)
    result = run_once(backend, tmp_path, IMAGES, env=None)
    (stored,) = observed.of("result")
    # No file was saved: the rows (DE37b) without ``fullOutputPath``.
    assert stored["details"] == {"calls": []}
    text = text_of(stored["output"])
    assert f"[Could not save the full output: {NO_ENV}]" in text
    assert text.count(f"could not be saved: {NO_ENV}]") == 5
    assert not result.is_error


class Unusable(LocalExecutionEnv):
    """``create_temp_dir`` answers ``path`` and counts its calls; nothing is
    created."""

    made: list[str] = []
    path = ""

    def create_temp_dir(self, prefix: str | None = None, *, cancel: Any = None) -> Any:
        type(self).made.append(str(prefix))
        return Ok(type(self).path)


@needs_runtime
@pytest.mark.parametrize(
    "path", ["/tmp/" + "d" * 600, "/tmp/pi-codemode-\ud800", "/tmp/a\nb"]
)
def test_an_unusable_output_directory_is_neither_recorded_nor_used(
    tmp_path, monkeypatch, backend, observed, path
):
    isolated(monkeypatch, tmp_path)
    Unusable.made, Unusable.path = [], path
    writes: list[str] = []
    real = LocalExecutionEnv.write_file

    def write_file(self: Any, *args: Any, **kwargs: Any) -> Any:
        writes.append(args[0])
        return real(self, *args, **kwargs)

    monkeypatch.setattr(LocalExecutionEnv, "write_file", write_file)
    result = run_once(
        backend, tmp_path, IMAGES, env=lambda target: Unusable(cwd=str(tmp_path))
    )
    assert Unusable.made == ["pi-codemode-"]
    assert writes == []
    (stored,) = observed.of("result")
    text = text_of(stored["output"])
    assert f"[Could not save the full output: {UNUSABLE_DIR}]" in text
    assert text.count(f"could not be saved: {UNUSABLE_DIR}]") == 5
    # No file was saved: the rows (DE37b) without ``fullOutputPath``.
    assert stored["details"] == {"calls": []}
    text.encode("utf-8")
    assert not result.is_error


class Failing(LocalExecutionEnv):
    def write_file(self, path: str, content: Any, *, cancel: Any = None) -> Any:
        return Err(FileError("unknown", "broken\ndisk \udcff here", path))


@needs_runtime
def test_a_failing_write_with_a_lone_surrogate_is_one_valid_line(
    tmp_path, monkeypatch, backend, observed
):
    isolated(monkeypatch, tmp_path)
    env_root(tmp_path, monkeypatch)
    result = run_once(
        backend, tmp_path, IMAGES, env=lambda target: Failing(cwd=str(tmp_path))
    )
    (stored,) = observed.of("result")
    text = text_of(stored["output"])
    assert "[Could not save the full output: broken disk � here]" in text
    assert text.count("could not be saved: broken disk � here]") == 5
    text.encode("utf-8")
    assert not result.is_error


READ_IMAGE = 'image(tools.read({"path": "dot.png"}))\ntext("shown")\n'


@needs_runtime
def test_a_read_image_shown_with_image_is_saved_and_labelled(
    tmp_path, monkeypatch, backend, observed
):
    """U53's code mode cell: the durable ``read`` resolves with an image's
    block, which ``image()`` shows; it is saved and labelled."""
    isolated(monkeypatch, tmp_path)
    temp = env_root(tmp_path, monkeypatch)
    data = png(8, 6)
    (tmp_path / "dot.png").write_bytes(data)
    result = run_once(backend, tmp_path, READ_IMAGE)
    assert not result.is_error, result.content.value
    (directory,) = temp.iterdir()
    assert (directory / "image-1.png").read_bytes() == data
    (stored,) = observed.of("result")
    assert stored["output"][1] == {
        "type": "text",
        "text": f"[Image saved to {directory}/image-1.png (image/png, {len(data)} bytes)]",
    }
    assert stored["output"][2]["type"] == "image"
    assert stored["output"][3] == {"type": "text", "text": "shown"}
    assert [type(block) for block in blocks_of(result)] == [
        TextContent,
        TextContent,
        ImageContent,
        TextContent,
    ]


@needs_runtime
@pytest.mark.parametrize("kind", ["deadline", "completed"])
def test_a_deadline_that_passed_while_interrupted_writes_no_output(
    rig, tmp_path, monkeypatch, kind
):
    """Decision 12: the deadline's result is the script's own failure with
    the call it had made, without a worker, a new call or an output
    directory; the same rerun that completes records its directory."""
    import test_durable_codemode_replay as replay

    temp = env_root(tmp_path, monkeypatch)
    env = LocalExecutionEnv(cwd=str(tmp_path))
    monkeypatch.setattr(
        replay, "CodemodeCallSetup", functools.partial(CodemodeCallSetup, env=env)
    )
    found: list[Any] = []

    def after(api: Any) -> None:
        async def read(tx: Any) -> Any:
            return (await tx.doc(RUN_DOC)).snapshot().thaw().get("outputDir")

        found.append(api.commit(read))

    port = Attempts(
        tmp_path,
        entries_after(1),
        refusal("deadline") if kind == "deadline" else None,
        after=after,
    )
    result = rig.run(
        'tools.echo({"v": 1})\ntools.echo({"v": 2})\ntext("x" * 60_000)\n', port
    )
    (stored,) = port.of("rerun", "result")
    (details,) = port.details("rerun")
    if kind == "completed":
        (directory,) = temp.iterdir()
        assert found == [str(directory)]
        # Pi's ``{...details, fullOutputPath}``: the rows (DE37b) beside it.
        assert list(details) == ["calls", "fullOutputPath"]
        assert details["fullOutputPath"] == f"{directory}/output.txt"
        assert [(row["name"], row["status"]) for row in details["calls"]] == [
            ("echo", "ok"),
            ("echo", "ok"),
        ]
        return
    # Decided before the rerun's worker: the first call's row, no output file.
    assert [(row["name"], row["status"]) for row in details["calls"]] == [
        ("echo", "ok")
    ]
    assert "fullOutputPath" not in details
    text = "".join(block["text"] for block in stored["output"])
    assert "Script timed out: its deadline passed while it was not running." in text
    assert stored["isError"] is True
    assert result.is_error
    assert found == [None]
    assert list(temp.iterdir()) == []
    assert runs(tmp_path) == ["1"]


# -- stable paths across a crash -----------------------------------------------------------

CHILD = r"""
import os, signal, sys, tempfile, threading
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]).parent))
root, cut, code = Path(sys.argv[2]), sys.argv[3], sys.argv[4]
tempfile.tempdir = str(root / "tmp")
from test_durable_codemode_output import output_host
from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage

def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # Stay here until the kernel delivers the signal.
    threading.Event().wait(30)
    raise AssertionError("SIGKILL was not delivered")

real = LocalExecutionEnv.write_file

def write_file(self, path, content, *, cancel=None):
    if cut == "dir":
        die()
    written = real(self, path, content, cancel=cancel)
    if path.endswith("/output.txt"):
        die()
    return written

LocalExecutionEnv.write_file = write_file
session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="create"))
host = output_host(session, root, code)
host.submit(host.create())
raise AssertionError("the cut was not reached")
"""


def run_child(root: Path, cut: str, code: str) -> None:
    child = subprocess.run(
        [sys.executable, "-c", CHILD, str(TESTS_DIR), str(root), cut, code],
        timeout=120,
        env={**os.environ},
        capture_output=True,
        text=True,
        check=False,
    )
    assert child.returncode == -signal.SIGKILL, child.stderr[-4000:]
    with closing(sqlite3.connect(root / "session.sqlite")) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def recorded_dir(root: Path) -> str | None:
    session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="open"))
    try:
        run = session.snapshot(RUN_DOC, task_id=codemode_task(session)["id"])
        value = {} if run is None else cast(dict[str, Any], run.value.thaw())
        return value.get("outputDir")
    finally:
        session.close(timeout=10)


def resume(root: Path, code: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    import asyncio

    session = Session(open_sqlite_storage(str(root / "session.sqlite"), mode="open"))
    observed = Observed()
    monkeypatch.setattr(codemode_journal, "_observe", observed)
    try:
        host = output_host(session, root, "")
        scheduler = host.open()
        generation = next(
            r for r in scheduler.inspect() if r.to_tree()["kind"] == "pi.generation"
        )
        asyncio.run(asyncio.wait_for(scheduler.await_task(generation.id), 60))
        (stored,) = observed.of("result")
        return stored
    finally:
        session.close(timeout=10)


@needs_runtime
@pytest.mark.parametrize("cut", ["spill", "dir"])
def test_a_rerun_after_a_crash_writes_to_the_same_paths(tmp_path, monkeypatch, cut):
    """Pi "writes the result's files to the same paths when it reruns after
    a crash". ``spill``: killed after ``output.txt`` was written, before the
    result's commit. ``dir``: killed after ``outputDir``'s commit, before
    any file. The rerun uses the recorded directory and creates no other."""
    isolated(monkeypatch, tmp_path)
    temp = env_root(tmp_path, monkeypatch)
    run_child(tmp_path, cut, CUT)
    (directory,) = temp.iterdir()
    assert recorded_dir(tmp_path) == str(directory)
    before = sorted(p.name for p in directory.iterdir())
    assert before == (["output.txt"] if cut == "spill" else [])
    if cut == "spill":
        assert (directory / "output.txt").read_text() == "x" * 60_000
    stored = resume(tmp_path, CUT, monkeypatch)
    assert stored["details"] == {
        "calls": [],
        "fullOutputPath": f"{directory}/output.txt",
    }
    assert [p.name for p in temp.iterdir()] == [directory.name]
    assert sorted(p.name for p in directory.iterdir()) == ["output.txt"]
    assert (directory / "output.txt").read_text() == "x" * 60_000


def test_lone_surrogates_in_the_body_become_replacement_characters():
    """Review round 1: script text, console output and an error message
    with lone surrogates are made valid before the budget and the spill, so
    the preview and ``output.txt`` hold the same valid text."""
    write = Recorder()
    script = outcome(
        "a\ud800" * 30_000,
        ConsoleText("p\udfff\n"),
        error=ScriptError(ErrorKind.SCRIPT, "ValueError: \ud83d"),
    )
    result = formatted(script, write)
    text = within_the_native_bound(result.content)
    text.encode("utf-8")
    spilled = write.files["output.txt"]
    assert isinstance(spilled, str)
    spilled.encode("utf-8")
    assert spilled.startswith("a\ufffd" * 3)
    assert "p\ufffd\n" in spilled and spilled.endswith(
        "ValueError: \ufffd\n\nNo tool calls were made."
    )


def test_a_zero_line_budget_keeps_no_tail_line():
    """Review round 1: ``[-0:]`` would keep every line."""
    write = Recorder()
    result = formatted(
        outcome("\n".join("x" for _ in range(250))),
        write,
        limits=Limits(MAX_BYTES, 100),
    )
    head, tail = head_and_tail(result.content[1]["text"])
    assert (head, tail) == ("", "")
    assert len(text_of(result.content).split("\n")) <= 100


SURROGATE_SCRIPT = (
    'text("a\\ud800" * 30_000)\nprint("p\\udfff")\nraise ValueError("\\ud83d")\n'
)


@needs_runtime
def test_a_script_with_lone_surrogates_keeps_its_result(
    tmp_path, monkeypatch, backend, observed
):
    isolated(monkeypatch, tmp_path)
    env_root(tmp_path, monkeypatch)
    result = run_once(backend, tmp_path, SURROGATE_SCRIPT)
    assert result.is_error
    assert result.content.value.startswith("Script failed\n"), result.content.value
    (stored,) = observed.of("result")
    path = stored["details"]["fullOutputPath"]
    Path(path).read_text(encoding="utf-8")
    text_of(stored["output"]).encode("utf-8")
