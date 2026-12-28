"""The DE33g cases of phase ``coding-tools-v1``.

Prints the case list as JSON. ``coding_tools_capture.mts`` runs Pi durable
1.12.0's ``createCodingTools`` tools (and ``createPowerShellTool``) over it,
each call over Pi's ``fakeApi`` and an in-memory fake environment, and
prints the observations (``tests/fixtures/durable/coding-tools-v1.expected.json``);
``tests/durable/test_coding_tools_comparison.py`` runs pipy's tools over the
same cases, a Python fake environment with the same rules and the same API,
and compares:

    python -I scripts/durable_reference/coding_tools_cases.py > cases.json
    node scripts/durable_reference/coding_tools_capture.mts <snapshot> cases.json

A case names the tool, its arguments (``prepare``: run the tool's argument
repair first, as the Harness does), the files of the fake environment
(working directory ``/work``, contents base64), whether ``read`` has an
image processor (Photon in Pi, Pillow here), the agent's model input, the
output window the call API offers and the scripted runs of ``exec``. The
image fixtures are built here from bytes, so they need no image library.
"""

import base64
import json
import struct
import sys
import unicodedata
import zlib

WORK = "/work"


def b64(data):
    return base64.b64encode(data).decode("ascii")


def text(value):
    return value.encode("utf-8")


def chunk(kind, data):
    body = kind + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))


def png(width, height, extra=b""):
    """Red RGBA pixels with a green top-left pixel (Pi ``pixels``); ``extra``
    chunks go after the header."""
    rgba = bytearray(b"\xff\x00\x00\xff" * (width * height))
    rgba[0:4] = b"\x00\xff\x00\xff"
    stride = width * 4
    raw = b"".join(
        b"\x00" + bytes(rgba[y * stride : (y + 1) * stride]) for y in range(height)
    )
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + extra
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def apng(width, height):
    """An animated PNG: an ``acTL`` chunk right after the header (Pi treats
    it as text, since providers take no animation)."""
    return png(width, height, chunk(b"acTL", struct.pack(">II", 1, 0)))


def gif(width, height):
    data = bytearray(
        base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")
    )
    data[6:8] = struct.pack("<H", width)
    data[8:10] = struct.pack("<H", height)
    return bytes(data)


def bmp(width, height):
    """A blue 24-bit BMP, which providers do not take inline."""
    row = (width * 3 + 3) // 4 * 4
    size = 54 + row * height
    header = b"BM" + struct.pack("<IHHI", size, 0, 0, 54)
    info = struct.pack(
        "<IiiHHIIiiII", 40, width, height, 1, 24, 0, row * height, 0, 0, 0, 0
    )
    pixel_row = (b"\xff\x00\x00" * width).ljust(row, b"\x00")
    return header + info + pixel_row * height


def case(name, tool, args, files=None, **extra):
    found = {
        "name": name,
        "tool": tool,
        "args": args,
        "files": {path: b64(data) for path, data in (files or {}).items()},
    }
    found.update(extra)
    return found


LINES = "\n".join(f"Line {i + 1}" for i in range(2500))
TEN = "".join(f"line {i}\n" for i in range(1, 11))
EDITABLE = "alpha\nbeta\ngamma\ndelta\nepsilon\nzeta\neta\ntheta\n"
SMALL_PNG = png(2, 2)
NFD = unicodedata.normalize("NFD", "café")


def run(chunks, exit_code=0, spill=None):
    found = {"chunks": chunks, "exitCode": exit_code}
    if spill is not None:
        found["spillPath"] = spill
    return found


def failure(code, message, spill=None):
    found = {"error": {"code": code, "message": message}}
    if spill is not None:
        found["error"]["spillPath"] = spill
    return found


def out(text_, stream="stdout", skipped=None):
    found = {"text": text_, "stream": stream}
    if skipped is not None:
        found["skipped"] = skipped
    return found


WINDOW = {"maxBytes": 64, "maxLines": 4, "minIntervalMs": 200, "bytesPerSecond": 131072}

CASES = [
    # -- read: text (Pi tools.test.ts "read" and tools-read-differential) --
    case(
        "read-text",
        "read",
        {"path": "a.txt"},
        {f"{WORK}/a.txt": text("hello\nworld\n")},
    ),
    case(
        "read-absolute", "read", {"path": f"{WORK}/a.txt"}, {f"{WORK}/a.txt": text("x")}
    ),
    case(
        "read-offset-limit",
        "read",
        {"path": "ten.txt", "offset": 3, "limit": 2},
        {f"{WORK}/ten.txt": text(TEN)},
    ),
    case(
        "read-fractional",
        "read",
        {"path": "ten.txt", "offset": 2.5, "limit": 1.5},
        {f"{WORK}/ten.txt": text(TEN)},
    ),
    case(
        "read-negative-offset",
        "read",
        {"path": "ten.txt", "offset": -4, "limit": 2},
        {f"{WORK}/ten.txt": text(TEN)},
    ),
    case(
        "read-lines", "read", {"path": "large.txt"}, {f"{WORK}/large.txt": text(LINES)}
    ),
    case(
        "read-lines-newline",
        "read",
        {"path": "even.txt"},
        {f"{WORK}/even.txt": text("".join(f"l{i}\n" for i in range(2000)))},
    ),
    case(
        "read-first-line-over-bytes",
        "read",
        {"path": "wide.txt"},
        {f"{WORK}/wide.txt": text("é" * 40000 + "\nnext\n")},
    ),
    case(
        "read-offset-past-end",
        "read",
        {"path": "a.txt", "offset": 10},
        {f"{WORK}/a.txt": text("one\ntwo\n")},
    ),
    case(
        "read-huge-offset",
        "read",
        {"path": "a.txt", "offset": 2.5e20},
        {f"{WORK}/a.txt": text("one\n")},
    ),
    case("read-missing", "read", {"path": "absent.txt"}),
    case(
        "read-directory",
        "read",
        {"path": "dir"},
        {f"{WORK}/dir/inner.txt": text("x")},
    ),
    case(
        "read-bom-crlf",
        "read",
        {"path": "bom.txt"},
        {f"{WORK}/bom.txt": b"\xef\xbb\xbfone\r\ntwo\r\n"},
    ),
    case(
        "read-invalid-utf8",
        "read",
        {"path": "bad.txt"},
        {f"{WORK}/bad.txt": b"a\xff\xfeb\xe2\x82\nc\xf0\x9f\x98\x80\n"},
    ),
    case("read-empty", "read", {"path": "empty.txt"}, {f"{WORK}/empty.txt": b""}),
    # -- read: paths (resolveReadToolPath) --
    case("read-at-path", "read", {"path": "@a.txt"}, {f"{WORK}/a.txt": text("at\n")}),
    case(
        "read-unicode-space",
        "read",
        {"path": "my file.txt"},
        {f"{WORK}/my file.txt": text("space\n")},
    ),
    case(
        "read-am-pm",
        "read",
        {"path": "Shot 1.00 PM.txt"},
        {f"{WORK}/Shot 1.00 PM.txt": text("narrow\n")},
    ),
    case(
        "read-nfd",
        "read",
        {"path": "café.txt"},
        {f"{WORK}/{NFD}.txt": text("nfd\n")},
    ),
    case(
        "read-curly-apostrophe",
        "read",
        {"path": "it's.txt"},
        {f"{WORK}/it’s.txt": text("curly\n")},
    ),
    # -- read: images (Pi tools-images.test.ts) --
    case("read-png", "read", {"path": "a.png"}, {f"{WORK}/a.png": SMALL_PNG}),
    case(
        "read-png-text-model",
        "read",
        {"path": "a.png"},
        {f"{WORK}/a.png": SMALL_PNG},
        model={"input": ["text"]},
    ),
    case(
        "read-png-vision-model",
        "read",
        {"path": "a.png"},
        {f"{WORK}/a.png": SMALL_PNG},
        model={"input": ["text", "image"]},
    ),
    case("read-gif", "read", {"path": "a.gif"}, {f"{WORK}/a.gif": gif(1, 1)}),
    case(
        "read-gif-too-wide", "read", {"path": "w.gif"}, {f"{WORK}/w.gif": gif(3000, 1)}
    ),
    case(
        "read-png-too-large",
        "read",
        {"path": "big.png"},
        {f"{WORK}/big.png": SMALL_PNG + bytes(3_600_000)},
    ),
    case("read-bmp", "read", {"path": "a.bmp"}, {f"{WORK}/a.bmp": bmp(3, 2)}),
    case("read-apng", "read", {"path": "a.png"}, {f"{WORK}/a.png": apng(1, 1)}),
    case(
        "read-png-processor-pass",
        "read",
        {"path": "a.png"},
        {f"{WORK}/a.png": SMALL_PNG},
        images=True,
    ),
    case(
        "read-png-processor-scale",
        "read",
        {"path": "long.png"},
        {f"{WORK}/long.png": png(3000, 100)},
        images=True,
    ),
    case(
        "read-bmp-processor",
        "read",
        {"path": "a.bmp"},
        {f"{WORK}/a.bmp": bmp(3, 2)},
        images=True,
    ),
    case(
        "read-png-processor-text-model",
        "read",
        {"path": "long.png"},
        {f"{WORK}/long.png": png(3000, 100)},
        images=True,
        model={"input": ["text"]},
    ),
    case("read-no-env", "read", {"path": "a.txt"}, env=False),
    # -- write --
    case(
        "write-nested",
        "write",
        {"path": "sub/dir/new.txt", "content": "fresh\n"},
    ),
    case(
        "write-overwrite-at",
        "write",
        {"path": "@a.txt", "content": "über\n"},
        {f"{WORK}/a.txt": text("old\n")},
    ),
    case(
        "write-absolute",
        "write",
        {"path": "/elsewhere/b.txt", "content": ""},
    ),
    case(
        "write-directory",
        "write",
        {"path": "dir", "content": "x"},
        {f"{WORK}/dir/inner.txt": text("x")},
    ),
    case("write-no-env", "write", {"path": "a.txt", "content": "x"}, env=False),
    # -- edit (Pi tools.test.ts "edit", prepareEditArguments) --
    case(
        "edit-disjoint",
        "edit",
        {
            "path": "e.txt",
            "edits": [
                {"oldText": "beta", "newText": "BETA"},
                {"oldText": "eta\ntheta", "newText": "ETA\nTHETA"},
            ],
        },
        {f"{WORK}/e.txt": text(EDITABLE)},
        prepare=True,
    ),
    case(
        "edit-json-string",
        "edit",
        {"path": "e.txt", "edits": json.dumps([{"oldText": "gamma", "newText": "G"}])},
        {f"{WORK}/e.txt": text(EDITABLE)},
        prepare=True,
    ),
    case(
        "edit-top-level",
        "edit",
        {"path": "e.txt", "oldText": "delta", "newText": "D"},
        {f"{WORK}/e.txt": text(EDITABLE)},
        prepare=True,
    ),
    case(
        "edit-single-object",
        "edit",
        {"path": "e.txt", "edits": {"oldText": "zeta", "newText": "Z"}},
        {f"{WORK}/e.txt": text(EDITABLE)},
        prepare=True,
    ),
    case(
        "edit-duplicate",
        "edit",
        {"path": "d.txt", "edits": [{"oldText": "x", "newText": "y"}]},
        {f"{WORK}/d.txt": text("x\nx\n")},
        prepare=True,
    ),
    case(
        "edit-not-found",
        "edit",
        {"path": "e.txt", "edits": [{"oldText": "omega", "newText": "w"}]},
        {f"{WORK}/e.txt": text(EDITABLE)},
        prepare=True,
    ),
    case(
        "edit-overlap",
        "edit",
        {
            "path": "e.txt",
            "edits": [
                {"oldText": "alpha\nbeta", "newText": "a"},
                {"oldText": "beta\ngamma", "newText": "b"},
            ],
        },
        {f"{WORK}/e.txt": text(EDITABLE)},
        prepare=True,
    ),
    case(
        "edit-empty-edits",
        "edit",
        {"path": "e.txt", "edits": []},
        {f"{WORK}/e.txt": text(EDITABLE)},
        prepare=True,
    ),
    case(
        "edit-bom-crlf",
        "edit",
        {"path": "w.txt", "edits": [{"oldText": "two\nthree", "newText": "2\n3"}]},
        {f"{WORK}/w.txt": b"\xef\xbb\xbfone\r\ntwo\r\nthree\r\n"},
        prepare=True,
    ),
    case(
        "edit-fuzzy-quotes",
        "edit",
        {"path": "q.txt", "edits": [{"oldText": 'say "hi"', "newText": "say hello"}]},
        {f"{WORK}/q.txt": text("x\nsay “hi”   \ny\n")},
        prepare=True,
    ),
    case(
        "edit-missing",
        "edit",
        {"path": "absent.txt", "edits": [{"oldText": "a", "newText": "b"}]},
        prepare=True,
    ),
    case(
        "edit-directory",
        "edit",
        {"path": "dir", "edits": [{"oldText": "a", "newText": "b"}]},
        {f"{WORK}/dir/inner.txt": text("x")},
        prepare=True,
    ),
    case(
        "edit-no-env",
        "edit",
        {"path": "e.txt", "edits": [{"oldText": "a", "newText": "b"}]},
        prepare=True,
        env=False,
    ),
    # -- bash (Pi tools.test.ts "bash") --
    case("bash-ok", "bash", {"command": "echo hi"}, runs=[run([out("hi\n")])]),
    case(
        "bash-streams",
        "bash",
        {"command": "both"},
        runs=[run([out("one\n"), out("two\n", "stderr"), out("thr"), out("ee\n")])],
    ),
    case(
        "bash-exit",
        "bash",
        {"command": "false"},
        runs=[run([out("failing\n", "stderr")], exit_code=2)],
    ),
    case(
        "bash-spill",
        "bash",
        {"command": "big"},
        runs=[run([out("tail\n")], spill="/tmp/pi-bash-1.log")],
    ),
    case(
        "bash-timeout",
        "bash",
        {"command": "sleep 9", "timeout": 5},
        runs=[failure("timeout", "timeout:5000", spill="/tmp/pi-bash-2.log")],
    ),
    case(
        "bash-timeout-fraction",
        "bash",
        {"command": "sleep 9", "timeout": 0.25},
        runs=[failure("timeout", "timeout")],
    ),
    case("bash-timeout-zero", "bash", {"command": "x", "timeout": 0}),
    case("bash-timeout-negative", "bash", {"command": "x", "timeout": -1}),
    case("bash-timeout-over", "bash", {"command": "x", "timeout": 3000000}),
    case(
        "bash-timeout-max",
        "bash",
        {"command": "x", "timeout": 2147483.647},
        runs=[run([])],
    ),
    case(
        "bash-aborted",
        "bash",
        {"command": "x"},
        runs=[failure("aborted", "aborted")],
    ),
    case(
        "bash-shell-unavailable",
        "bash",
        {"command": "x"},
        runs=[failure("shell_unavailable", "No shell found")],
    ),
    case(
        "bash-window-skip",
        "bash",
        {"command": "seq"},
        window=WINDOW,
        runs=[
            run(
                [
                    out(
                        "".join(f"{i}\n" for i in (7, 8, 9, 10, 11)),
                        skipped={"bytes": 12, "newlines": 6, "endsWithNewline": True},
                    )
                ]
            )
        ],
    ),
    case("bash-no-output", "bash", {"command": "true"}, runs=[run([])]),
    case("bash-no-env", "bash", {"command": "x"}, env=False),
    # -- powershell (Pi tools.test.ts "powershell") --
    case(
        "powershell-pwsh",
        "powershell",
        {"command": "Write-Output 'héllo'"},
        programs=["pwsh"],
        runs=[run([out("héllo\n")])],
    ),
    case(
        "powershell-fallback",
        "powershell",
        {"command": "Get-Date"},
        programs=["powershell"],
        runs=[run([out("today\n")])],
    ),
    case(
        "powershell-missing",
        "powershell",
        {"command": "Get-Date"},
        programs=[],
    ),
    case(
        "powershell-exit",
        "powershell",
        {"command": "exit 3"},
        programs=["pwsh"],
        runs=[run([], exit_code=3)],
    ),
]


def cases():
    names = [each["name"] for each in CASES]
    assert len(names) == len(set(names)), "duplicate case names"
    return {"cwd": WORK, "cases": CASES}


if __name__ == "__main__":
    json.dump(cases(), sys.stdout, ensure_ascii=False, indent=1)
    sys.stdout.write("\n")
