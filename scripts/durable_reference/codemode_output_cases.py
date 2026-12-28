"""The DE37d layout cases (``tests/fixtures/durable/codemode-output-v1.expected.json``).

Prints the case list as JSON; ``codemode_output_capture.mts`` runs Pi
durable 1.12.0's ``formatResult`` (``packages/durable/src/codemode/output.ts``)
over it with a recording writer, once with Pi's limits and once with the
native output bound (DE37 decision 9):

    python -I scripts/durable_reference/codemode_output_cases.py > cases.json
    node scripts/durable_reference/codemode_output_capture.mts <pi checkout> cases.json

Each case is a ``CodemodeResult`` (text, console and image items, a value,
the four error kinds) and the options ``formatResult`` takes besides the
limits: ``generatedImages``, ``wallMs``, ``maxOutputTokens``, ``calls`` and
the writer (``dir`` for the paths, ``fail`` mapping a file name to its
error, or ``missing`` for no execution environment).
``tests/durable/test_codemode_output_comparison.py`` imports :data:`CASES`.
"""

import base64
import json
import sys

OUT = "/tmp/pi-codemode-out"
# A writer error with line breaks and more than 200 characters (the
# declared projection ``error-label``).
LONG_ERROR = "EACCES: permission denied\n" + "while writing the file; " * 12 + "\ttab"


def text(value, console=False):
    item = {"type": "text", "text": value}
    if console:
        item["console"] = True
    return item


def image(number, mime="image/png"):
    data = base64.b64encode(b"img%05d" % number).decode()
    return {"type": "image", "data": data, "mimeType": mime}


def ok(*output, **value):
    return {"ok": True, "output": list(output), **value}


def failed(kind, message, *output, **extra):
    return {
        "ok": False,
        "error": {"kind": kind, "message": message, **extra},
        "output": list(output),
    }


def case(name, result, **options):
    return {
        "id": name,
        "result": result,
        "generatedImages": options.get("generatedImages", 0),
        "wallMs": options.get("wallMs", 1234),
        "maxOutputTokens": options.get("maxOutputTokens", 10_000),
        "calls": options.get("calls", []),
        "write": options.get("write", {"dir": OUT}),
    }


CALLS = [
    {"name": "echo", "status": "ok"},
    {"name": "fails", "status": "error"},
    {"name": "hold", "status": "cancelled"},
]
LINES = "".join(f"line {n:05d} of the script's output\n" for n in range(1, 1001))
CJK = "検索結果の文書" * 3000
# A head ending and a tail starting inside an astral character: the head
# and the tail budgets are 6400 units each under the native bound; 1003
# middle units make the removed units 1005 (Pi) and 1007 (native), the
# same 252 tokens.
ASTRAL = "a" * 6399 + "😀" + "m" * 1003 + "😀" + "b" * 6399

CASES = [
    # Pi "lays out text items, console lines, and the returned value under a header".
    case(
        "layout",
        ok(
            text("one"),
            text("printed", console=True),
            text("two"),
            text("more", console=True),
            value={"answer": 42, "list": [1, "x"]},
        ),
        wallMs=1250,
    ),
    case("single-text", ok(text("only this"))),
    case("string-value", ok(value="the value")),
    case("null-value", ok(text("before"), value=None)),
    case("empty", ok(), wallMs=0),
    case("text-without-newline-joins", ok(text("a\n"), text(""), text("b"))),
    case(
        "console-lines",
        ok(text("", console=True), text("x\ny", console=True), text("z", console=True)),
    ),
    case(
        "items-around-an-image",
        ok(text("a"), image(1), text("b"), text("c", console=True)),
    ),
    # Pi "reports a failed script with its error and the calls already made".
    case(
        "script-error",
        failed("script", "the script gives up", text("partial"), name="RuntimeError"),
        calls=CALLS,
    ),
    case("script-error-unnamed", failed("script", "no name")),
    case(
        "script-error-stack",
        failed(
            "script",
            "boom",
            name="TypeError",
            stack="TypeError: boom\n    at main (script.js:3:9)",
        ),
        calls=CALLS[:1],
    ),
    case(
        "timeout",
        failed("timeout", "the deadline of 1000 ms passed", text("so far")),
        calls=CALLS,
    ),
    case("aborted", failed("aborted", "the call was aborted"), calls=CALLS[2:]),
    case("sandbox", failed("sandbox", "the worker ended by signal 9")),
    # toFixed(1): the exact binary value rounded half up.
    case("wall-time-1150", ok(text("t")), wallMs=1150),
    case("wall-time-59999", ok(text("t")), wallMs=59_999),
    case("wall-time-large", ok(text("t")), wallMs=123_456_789),
    case("generated-images-note", ok(text("made two")), generatedImages=2),
    case("generated-image-note-one", ok(), generatedImages=1),
    case("generated-images-shown", ok(image(1)), generatedImages=3),
    # Pi "saves images to files and names them next to the image".
    case(
        "images",
        ok(
            text("look"),
            image(1),
            image(2, "image/jpeg"),
            image(1),
            image(3, "image/gif"),
            image(4, "image/webp"),
            image(5, "image/bmp"),
            text("after"),
        ),
    ),
    case(
        "image-write-fails",
        ok(image(1), image(2), text("kept")),
        write={"dir": OUT, "fail": {"image-2.png": LONG_ERROR}},
    ),
    case(
        "no-environment",
        ok(text(LINES), image(1), image(2)),
        write={"missing": True},
    ),
    # Pi "cuts text past the token budget to its start and end, with the
    # full text in a file": by units under the native bound only.
    case("cut-by-units", ok(text(LINES), image(1), text("tail end"))),
    case("cut-small-budget", ok(text(LINES), image(1)), maxOutputTokens=100),
    case("cut-cjk", ok(text(CJK))),
    # By lines: 3000 short lines, 950 kept at each end.
    case("cut-by-lines", ok(text("\n".join(f"{n}" for n in range(3000))))),
    case(
        "cut-spill-fails",
        ok(text(LINES)),
        write={"dir": OUT, "fail": {"output.txt": LONG_ERROR}},
    ),
    case(
        "cut-failed-script",
        failed("script", "late failure", text(LINES), name="ValueError"),
        calls=CALLS,
    ),
    case("cut-astral-boundary", ok(text(ASTRAL))),
    # More than 16 images (the declared projection ``images-shown``).
    case(
        "many-images",
        ok(text("start"), *[image(n) for n in range(1, 21)]),
        write={"dir": OUT, "fail": {"image-19.png": "disk full"}},
    ),
]


def main():
    sys.stdout.write(json.dumps(CASES, ensure_ascii=True, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
