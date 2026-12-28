"""DE33g, phase ``coding-tools-v1``: pipy's coding tools against Pi's.

``scripts/durable_reference/coding_tools_capture.mts`` runs Pi durable
1.5.0's ``createCodingTools`` tools and ``createPowerShellTool`` over the
cases of ``scripts/durable_reference/coding_tools_cases.py`` (Pi's
``fakeApi`` of ``tools.test.ts`` and an in-memory environment) and records
what each call returns, reports, streams, runs and leaves in the files;
``tests/fixtures/durable/coding-tools-v1.expected.json`` is its output on
the pinned Node. Here ``create_coding_tools`` (and ``coding_tool`` of
``create_powershell_tool``) runs over the same cases, a Python environment
with the same rules and the same call API, and must give the same
observations, and the extension must declare the same tools. The script
``scripts/durable_coding_tools_comparison.py`` attests the Pi side.

What the projection maps, each a declared difference of an earlier slice:

* A thrown error is Pi's ``{thrown: message}``; pipy's tools return the
  error result Pi's Harness makes of it (no output of its own and a
  ``tool_error`` diagnostic last, DE33 decisions 14, 18, 24, 31), which
  projects to the same value. The tool task's ending (``completed`` here,
  ``failed`` in Pi) is outside this observation (decision 18).
* Native results carry no diagnostics: pipy reports each one through the
  context (decision 7), Pi's Harness puts the reported ones before the
  returned ones (``harness/tool.ts``), so both project to one list; Pi's
  ``warn`` is native's ``warning`` (decision 7).
* An empty text result: Pi returns no text item, native an empty
  ``output_text``; both project to no item. A shell tool's omitted output
  (``RETAINED_OUTPUT``) is Pi's absent ``output``.
* Images the processor re-encoded (Photon in Pi, Pillow here) differ in
  their bytes (decision 2): for cases with a processor whose image is not
  the file's own, only the MIME type and the dimensions are compared.

``SINCE_THE_PIN``, ``_image_is_named`` and ``SHELL_SINCE_THE_PIN`` declare,
with their exact observation, the cases where pipy follows a later Pi than the pinned 1.5.0 (docs/specs/
2026-12-28-durable-release-1.12-bridge.md). They leave when the pin moves.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pytest

from pipy_harness.native.agent.content import NO_STRUCTURED_CONTENT, ImageContent
from pipy_harness.native.agent.tool_details import NO_TOOL_DETAILS
from pipy_harness.native.durable.coding_tools.bash import create_powershell_tool
from pipy_harness.native.durable.coding_tools.extension import (
    CODING_TOOLS,
    coding_tool,
    create_coding_tools,
)
from pipy_harness.native.durable.coding_tools.image import image_dimensions
from pipy_harness.native.durable.coding_tools.pillow_images import pillow_images
from pipy_harness.native.durable.env.line_scan import LineScanner
from pipy_harness.native.durable.env.results import (
    Err,
    ExecutionError,
    FileError,
    Ok,
)
from pipy_harness.native.durable.env.types import (
    FileInfo,
    ShellExecResult,
    ShellOutputInfo,
    ShellOutputSkip,
    ShellOutputWindow,
)
from pipy_harness.native.tools.base import (
    RETAINED_OUTPUT,
    RetainedOutputSnapshot,
    ToolRequest,
    make_tool_request_id,
)

ROOT = Path(__file__).resolve().parents[2]
EXPECTED_PATH = ROOT / "tests/fixtures/durable/coding-tools-v1.expected.json"
EXPECTED = json.loads(EXPECTED_PATH.read_text(encoding="utf-8"))
_spec = importlib.util.spec_from_file_location(
    "coding_tools_cases", ROOT / "scripts/durable_reference/coding_tools_cases.py"
)
assert _spec and _spec.loader
cases_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cases_module)
CASES = cases_module.cases()
BY_NAME = {each["name"]: each for each in CASES["cases"]}
MTIME = 1767225600000
PILLOW = pillow_images()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def text(value: str) -> Any:
    """Text as the capture records it: itself up to 4096 UTF-8 bytes."""
    data = value.encode("utf-8")
    return value if len(data) <= 4096 else {"sha256": sha(data), "bytes": len(data)}


def image(data: str, mime_type: str) -> dict[str, Any]:
    raw = base64.b64decode(data)
    size = image_dimensions(raw, mime_type)
    return {
        "type": "image",
        "mimeType": mime_type,
        "sha256": sha(raw),
        "bytes": len(raw),
        "dimensions": None if size is None else list(size),
    }


def normalize(path: str) -> str:
    parts: list[str] = []
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
        else:
            parts.append(part)
    return "/" + "/".join(parts)


def basename(path: str) -> str:
    return path[path.rfind("/") + 1 :]


class Reader:
    def __init__(self, path: str, data: bytes) -> None:
        self.data = data
        self.information = FileInfo(basename(path), path, "file", len(data), MTIME)

    def info(self, *, cancel=None):
        return Ok(self.information)

    def read(self, offset, length, *, cancel=None):
        return Ok(self.data[offset : offset + length])

    def scan_lines(self, start_line, end_line=None, *, cancel=None):
        scanner = LineScanner(start_line, end_line)
        scanner.push(self.data)
        return Ok(scanner.finish())

    def close(self):
        pass


class FakeEnv:
    """The capture's in-memory environment: regular files under their
    absolute paths, directories implied by them, scripted ``exec`` runs."""

    id = "fake"

    def __init__(self, cwd, files, runs=(), programs=None):
        self.cwd = cwd
        self.files = {path: base64.b64decode(data) for path, data in files.items()}
        self.runs = list(runs)
        self.programs = programs
        self.exec_calls: list[dict[str, Any]] = []

    def _abs(self, path):
        return normalize(path if path.startswith("/") else f"{self.cwd}/{path}")

    def _is_dir(self, path):
        return path == "/" or any(name.startswith(path + "/") for name in self.files)

    def _info(self, path):
        data = self.files.get(path)
        if data is not None:
            return FileInfo(basename(path), path, "file", len(data), MTIME)
        if self._is_dir(path):
            return FileInfo(basename(path), path, "directory", 0, MTIME)
        return None

    def absolute_path(self, path, *, cancel=None):
        return Ok(self._abs(path))

    def join_path(self, parts, *, cancel=None):
        return Ok(normalize("/".join(parts)))

    def file_info(self, path, *, cancel=None):
        found = self._info(self._abs(path))
        if found is None:
            path = self._abs(path)
            return Err(
                FileError(
                    "not_found",
                    f"ENOENT: no such file or directory, lstat '{path}'",
                    path,
                )
            )
        return Ok(found)

    def exists(self, path, *, cancel=None):
        return Ok(self._info(self._abs(path)) is not None)

    def canonical_path(self, path, *, cancel=None):
        path = self._abs(path)
        if self._info(path) is None:
            return Err(
                FileError(
                    "not_found",
                    f"ENOENT: no such file or directory, realpath '{path}'",
                    path,
                )
            )
        return Ok(path)

    def read_text_file(self, path, *, cancel=None):
        path = self._abs(path)
        data = self.files.get(path)
        if data is not None:
            return Ok(data.decode("utf-8", "replace"))
        if self._is_dir(path):
            return Err(
                FileError(
                    "is_directory",
                    "EISDIR: illegal operation on a directory, read",
                    path,
                )
            )
        return Err(
            FileError(
                "not_found", f"ENOENT: no such file or directory, open '{path}'", path
            )
        )

    def write_file(self, path, content, *, cancel=None):
        path = self._abs(path)
        if self._is_dir(path):
            return Err(
                FileError(
                    "is_directory",
                    f"EISDIR: illegal operation on a directory, open '{path}'",
                    path,
                )
            )
        self.files[path] = (
            content.encode("utf-8") if isinstance(content, str) else content
        )
        return Ok(None)

    def open_binary_reader(self, path, *, no_follow=False, cancel=None):
        path = self._abs(path)
        data = self.files.get(path)
        if data is None:
            if self._is_dir(path):
                return Err(
                    FileError(
                        "is_directory",
                        "EISDIR: illegal operation on a directory, read",
                        path,
                    )
                )
            return Err(
                FileError(
                    "not_found",
                    f"ENOENT: no such file or directory, open '{path}'",
                    path,
                )
            )
        return Ok(Reader(path, data))

    def exec(
        self,
        command,
        *,
        cwd=None,
        env=None,
        inherit_env=True,
        timeout=None,
        on_output=None,
        spill=None,
        window=None,
        cancel=None,
    ):
        self.exec_calls.append(
            {
                "command": command if isinstance(command, str) else list(command),
                "cwd": cwd,
                "env": None if env is None else dict(env),
                "inheritEnv": inherit_env,
                "timeout": timeout,
                "spill": None
                if spill is None
                else {"afterBytes": spill.after_bytes, "afterLines": spill.after_lines},
                "window": None
                if window is None
                else {
                    "maxBytes": window.max_bytes,
                    "maxLines": window.max_lines,
                    "minIntervalMs": window.min_interval_ms,
                    "bytesPerSecond": window.bytes_per_second,
                },
            }
        )
        if (
            not isinstance(command, str)
            and self.programs is not None
            and command[0] not in self.programs
        ):
            return Err(ExecutionError("spawn_error", f"spawn {command[0]} ENOENT"))
        if not self.runs:
            return Err(ExecutionError("unknown", "no scripted run"))
        run = self.runs.pop(0)
        for chunk in run.get("chunks", ()):
            skipped = chunk.get("skipped")
            info = ShellOutputInfo(
                chunk["stream"],
                None
                if skipped is None
                else ShellOutputSkip(
                    skipped["bytes"], skipped["newlines"], skipped["endsWithNewline"]
                ),
            )
            if on_output is not None:
                on_output(chunk["text"], info)
        if "error" in run:
            error = ExecutionError(run["error"]["code"], run["error"]["message"])
            error.spill_path = run["error"].get("spillPath")
            return Err(error)
        return Ok(ShellExecResult(run.get("exitCode", 0), run.get("spillPath")))

    def snapshot(self):
        return {
            path: {"sha256": sha(data), "bytes": len(data)}
            for path, data in sorted(self.files.items())
        }


@dataclass(frozen=True)
class _Model:
    provider: str
    model_id: str


@dataclass(frozen=True)
class _Agent:
    model: _Model | None


class _ToolApi:
    def __init__(self, model):
        self.model = model

    def agent(self):
        return _Agent(None if self.model is None else _Model("fake", "model"))


@dataclass(frozen=True)
class _Spec:
    input: tuple[str, ...]
    model_id: str = "model"


class Models:
    """Pi ``api.models``: the case's model, whatever is asked."""

    def __init__(self, model):
        self.model = model

    def find(self, provider_name, model_id):
        return None if self.model is None else _Spec(tuple(self.model["input"]))


class Api:
    """Pi's ``fakeApi``: the environment, collected output (with what the
    environment skipped), reported diagnostics, the agent's model."""

    def __init__(self, env, window, model):
        self.env = env
        self.output_window = (
            None
            if window is None
            else ShellOutputWindow(
                window["maxBytes"],
                window["maxLines"],
                window["minIntervalMs"],
                window["bytesPerSecond"],
            )
        )
        self.cancel_event = threading.Event()
        self._bash_guard = None
        self.output_sink = None
        self.api = _ToolApi(model)
        self.streamed: list[tuple[str, Any]] = []
        self.reported: list[list[Any]] = []

    def output(self, chunk, skipped=None):
        self.streamed.append(
            (
                chunk,
                None
                if skipped is None
                else {
                    "bytes": skipped.bytes,
                    "newlines": skipped.newlines,
                    "endsWithNewline": skipped.ends_with_newline,
                },
            )
        )

    def retained_output(self):
        return RetainedOutputSnapshot(
            "".join(chunk for chunk, _ in self.streamed), False
        )

    def report_diagnostic(self, *, severity, message, code=None):
        self.reported.append(
            ["warn" if severity == "warning" else severity, code, message]
        )


def port_for(case):
    if case["tool"] == "powershell":
        return create_powershell_tool()
    images = PILLOW if case.get("images") else None
    extension = create_coding_tools(images, models=Models(case.get("model")))
    (tool,) = [t for t in extension.tools if t.name == case["tool"]]
    assert tool.registration is not None
    return tool.registration.port


def structured(value):
    if value is NO_STRUCTURED_CONTENT:
        return None
    if isinstance(value, str):
        return text(value)
    if isinstance(value, dict) and value.get("type") == "image":
        return image(value["data"], value["mimeType"])
    if isinstance(value, dict) and isinstance(value.get("output"), str):
        return {**value, "output": text(value["output"])}
    return value


def native_observation(case) -> dict[str, Any]:
    env = FakeEnv(
        CASES["cwd"],
        case["files"],
        case.get("runs", ()),
        case.get("programs") if case["tool"] == "powershell" else None,
    )
    api = Api(
        None if case.get("env") is False else env, case.get("window"), case.get("model")
    )
    port = port_for(case)
    arguments = case["args"]
    prepare = getattr(port, "prepare_arguments", None)
    if case.get("prepare") and prepare is not None:
        arguments = prepare(arguments)
    request = ToolRequest(make_tool_request_id(), port.definition.name, arguments)
    result = port.invoke(request, cast(Any, api))
    reported = api.reported
    blocks = tuple(result.blocks)
    own = (
        result.output_text is RETAINED_OUTPUT
        or result.output_text != ""
        or bool(blocks)
    )
    if (
        result.is_error
        and reported
        and reported[-1][:2] == ["error", "tool_error"]
        and (result.output_text is RETAINED_OUTPUT or not own)
    ):
        observed: dict[str, Any] = {"thrown": reported[-1][2]}
        reported = reported[:-1]
    else:
        if result.output_text is RETAINED_OUTPUT:
            output = None
        elif blocks:
            output = [
                image(b.data, b.mime_type)
                if isinstance(b, ImageContent)
                else text(b.text)
                for b in blocks
            ]
        else:
            output = [] if result.output_text == "" else [text(result.output_text)]
        observed = {
            "output": output,
            "isError": result.is_error,
            "details": None if result.details is NO_TOOL_DETAILS else result.details,
            "structured": structured(result.structured_content),
            "diagnostics": reported,
        }
        reported = []
    return {
        "result": observed,
        "reported": reported,
        "streamed": [[text(chunk), skipped] for chunk, skipped in api.streamed],
        "exec": env.exec_calls,
        "files": env.snapshot(),
    }


def pi_observation(name) -> dict[str, Any]:
    """Pi's raw observation with the reported diagnostics folded into a
    returned result (Pi's Harness puts them first)."""
    found = json.loads(json.dumps(EXPECTED["cases"][name]))
    result = found["result"]
    if "thrown" not in result:
        result["diagnostics"] = found["reported"] + result["diagnostics"]
        found["reported"] = []
    return found


def _at_is_a_name_read(found) -> None:
    """B02, Pi 1.11: a leading ``@`` is part of the name, so ``@a.txt`` is
    not ``a.txt``."""
    found["result"] = {
        "thrown": "ENOENT: no such file or directory, open '/work/@a.txt'"
    }


def _at_is_a_name_written(found) -> None:
    """B02, Pi 1.11: the write creates ``@a.txt`` and leaves ``a.txt``."""
    files = found["files"]
    files["/work/@a.txt"] = files["/work/a.txt"]
    files["/work/a.txt"] = {"sha256": sha(b"old\n"), "bytes": 4}


def _image_is_named(found, file, model) -> None:
    """B16, Pi 1.11 and 1.6: the diagnostic names the file, and a model
    without image input is named in the details, not in the text."""
    note = " The current model does not support images; it sees a placeholder instead."
    ((severity, code, message),) = found["result"]["diagnostics"]
    assert message.endswith(note) is ("image" not in model["input"])
    if message.endswith(note):
        found["result"]["details"] = {"imageUnsupportedByModel": "model"}
    message = message.removesuffix(note)
    message = message.replace("Read image file [", f"Read image file {file} [")
    found["result"]["diagnostics"] = [[severity, code, message]]


SINCE_THE_PIN = {
    "read-at-path": _at_is_a_name_read,
    "write-overwrite-at": _at_is_a_name_written,
}


def expected_observation(name) -> dict[str, Any]:
    """The pinned Pi's observation, or what a later Pi changed about it."""
    found = pi_observation(name)
    result = found["result"]
    if any(code == "image" for _, code, _ in result.get("diagnostics", ())):
        case = BY_NAME[name]
        model = case.get("model") or {"input": ["text", "image"]}
        _image_is_named(found, case["args"]["path"], model)
        assert found != pi_observation(name)
    if name in SINCE_THE_PIN:
        SINCE_THE_PIN[name](found)
        assert found != pi_observation(name)
    return found


def reencoded(case, observation):
    """Decision 2: an image the processor re-encoded keeps only its MIME
    type and dimensions."""
    if not case.get("images"):
        return observation
    file_hashes = {sha(base64.b64decode(data)) for data in case["files"].values()}
    result = observation["result"]

    def strip(item):
        if isinstance(item, dict) and item.get("type") == "image":
            if item["sha256"] not in file_hashes:
                return {k: v for k, v in item.items() if k not in ("sha256", "bytes")}
        return item

    if result.get("output"):
        result["output"] = [strip(item) for item in result["output"]]
    if result.get("structured") is not None:
        result["structured"] = strip(result["structured"])
    return observation


@pytest.mark.parametrize("name", sorted(BY_NAME))
def test_each_case_observes_what_pis_tool_does(name):
    case = BY_NAME[name]
    if case.get("images") and PILLOW is None:
        pytest.skip("Pillow (the images extra) is not installed")
    assert reencoded(case, native_observation(case)) == reencoded(
        case, expected_observation(name)
    )


def declaration(tool) -> dict[str, Any]:
    """A registry tool as the capture records Pi's registration."""
    registration = tool.registration
    definition = registration.port.definition
    limits = registration.output_limits
    return {
        "name": definition.name,
        "description": definition.description,
        "parameters": definition.input_schema,
        "structuredOutputSchema": definition.output_schema,
        "outputLimits": None if limits.retain is None else {"retain": limits.retain},
        "replay": registration.replay,
        "callers": None if tool.callers is None else list(tool.callers),
        "deferred": tool.deferred,
        "prepareArguments": hasattr(registration.port, "prepare_arguments"),
    }


# Pi 1.12's shell tools say more of their output (bridge row B14): what the
# pinned declaration says, and what Pi says since.
SHELL_SINCE_THE_PIN = {
    "Output is truncated to last ": "The output you see is truncated to last ",
    "Combined stdout and stderr: the retained tail, as the model sees it": (
        "Combined stdout and stderr, whole up to 1 MiB (or the tool's own byte "
        "limit, when higher). Longer output keeps its start and end around an "
        "omission marker; when the full output's file cannot be read, only its end."
    ),
    "Whether earlier output was dropped": (
        "Whether `output` omits part of the command's output"
    ),
}


def shell_since_the_pin(pinned):
    """A pinned shell declaration as Pi 1.12 makes it."""
    assert pinned["name"] in ("bash", "powershell")
    text = json.dumps(pinned, ensure_ascii=False)
    for old, new in SHELL_SINCE_THE_PIN.items():
        assert text.count(old) == 1
        text = text.replace(old, new)
    return json.loads(text)


def declared_tools(pinned):
    return [shell_since_the_pin(t) if t["name"] == "bash" else t for t in pinned]


def same(actual, expected):
    """Byte for byte, key order included: the model receives this JSON."""
    return json.dumps(actual, ensure_ascii=False) == json.dumps(
        expected, ensure_ascii=False
    )


def test_the_extension_declares_pis_tools():
    """``coding-tools`` holds Pi's four tools with Pi's names, descriptions,
    schemas (their JSON byte for byte), output schemas, output limits and
    replay; ``read`` lists BMP only with a processor."""
    extension = create_coding_tools()
    pi = EXPECTED["extension"]
    assert extension.name == CODING_TOOLS == pi["name"]
    assert same([declaration(t) for t in extension.tools], declared_tools(pi["tools"]))
    images = create_coding_tools(cast(Any, object()))
    assert same(
        [declaration(t) for t in images.tools], declared_tools(pi["withImages"])
    )
    assert same(
        declaration(coding_tool(create_powershell_tool())),
        shell_since_the_pin(pi["powershell"]),
    )


def test_the_cases_are_the_captured_cases():
    """The fixture was captured over exactly these cases."""
    assert sorted(EXPECTED["cases"]) == sorted(BY_NAME)


def test_a_changed_capture_fails_the_comparison():
    case = BY_NAME["edit-disjoint"]
    pi = pi_observation("edit-disjoint")
    pi["files"]["/work/e.txt"]["bytes"] += 1
    assert native_observation(case) != pi


def text_items(output) -> int:
    return sum(
        1 for item in output or () if not isinstance(item, dict) or "type" not in item
    )


@pytest.mark.parametrize("name", sorted(BY_NAME))
def test_every_result_has_at_most_one_text_block(name):
    """DE33f decision 42: Pi bounds several text blocks as one item, native
    slices the bound of their joined text back into the blocks. Results
    with one text block are bounded alike; every coding tool's result, Pi's
    and pipy's, has at most one, so the difference cannot reach them."""
    case = BY_NAME[name]
    if case.get("images") and PILLOW is None:
        pytest.skip("Pillow (the images extra) is not installed")
    pi = EXPECTED["cases"][name]["result"]
    assert text_items(pi.get("output")) <= 1
    native = native_observation(case)["result"]
    assert text_items(native.get("output")) <= 1
