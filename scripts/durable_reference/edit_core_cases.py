"""The DE33b edit-core cases (``tests/fixtures/durable/coding-edit-v1.expected.json``).

Prints the case list as JSON; ``edit_core_capture.mts`` runs Pi durable
1.12.0's edit core over it and adds the expected values:

    python -I scripts/durable_reference/edit_core_cases.py > cases.json
    node scripts/durable_reference/edit_core_capture.mts <pi checkout> cases.json

The first cases are Pi ``tools.test.ts``'s edit cases, then edit-diff rules
the tool tests do not reach, then seeded random edits.
"""

import json
import random
import sys


def e(o, n):
    return {"oldText": o, "newText": n}


long = "".join(f"line {i}\n" for i in range(1, 31))
edits = [
    # Pi tools.test.ts "edit" cases
    (
        "disjoint edits and both diff formats",
        "alpha\nbeta\ngamma\ndelta\n",
        "edit.txt",
        [e("alpha\n", "ALPHA\n"), e("gamma\n", "GAMMA\n")],
    ),
    (
        "overlapping edits",
        "one\ntwo\nthree\n",
        "edit.txt",
        [e("one\ntwo\n", "ONE\nTWO\n"), e("two\nthree\n", "TWO\nTHREE\n")],
    ),
    ("missing target text", "foo foo foo", "edit.txt", [e("bar", "baz")]),
    ("duplicate target text", "foo foo foo", "edit.txt", [e("foo", "bar")]),
    ("aborted edit, first", "alpha\nbeta\n", "file.txt", [e("alpha", "ALPHA")]),
    ("aborted edit, second", "ALPHA\nbeta\n", "file.txt", [e("beta", "BETA")]),
    ("edit through a symlink", "before\n", "link.txt", [e("before", "after")]),
    ("BOM and CRLF", "﻿one\r\ntwo\r\n", "edit.txt", [e("two", "TWO")]),
    # edit-diff.ts rules beyond the tool tests
    (
        "fuzzy smart quotes and trailing space",
        "const s = “hi”;   \nkeep   \nnext\n",
        "q.ts",
        [e('const s = "hi";', 'const s = "ho";')],
    ),
    (
        "fuzzy keeps unchanged lines byte for byte",
        "a – b  \nmid dle  \nend — x\n",
        "f.txt",
        [e("end - x", "END")],
    ),
    ("fuzzy with CRLF", "x = ‘a’\r\ny\r\n", "c.txt", [e("x = 'a'", "x = 'b'")]),
    (
        "CRLF in oldText",
        "one\r\ntwo\r\nthree\r\n",
        "c.txt",
        [e("one\r\ntwo", "1\r\n2")],
    ),
    ("no newline at the end", "a\nb", "n.txt", [e("b", "c")]),
    ("append without a newline", "a\nb", "n.txt", [e("b", "b\nc")]),
    ("add the final newline", "a\nb", "n.txt", [e("b", "b\n")]),
    ("delete everything", "x\n", "d.txt", [e("x\n", "")]),
    ("insert at the start", "x\n", "d.txt", [e("x\n", "new\nx\n")]),
    (
        "two hunks far apart",
        long,
        "long.txt",
        [e("line 2\n", "LINE 2\n"), e("line 25\n", "LINE 25\n")],
    ),
    (
        "hunks merged within twice the context",
        long,
        "long.txt",
        [e("line 2\n", "LINE 2\n"), e("line 10\n", "LINE 10\n")],
    ),
    (
        "hunks just apart",
        long,
        "long.txt",
        [e("line 2\n", "LINE 2\n"), e("line 12\n", "LINE 12\n")],
    ),
    (
        "change in the middle of a long file",
        long,
        "long.txt",
        [e("line 15\n", "fifteen\nand more\n")],
    ),
    ("empty oldText", "a\n", "e.txt", [e("", "x")]),
    ("empty oldText of several", "a\nb\n", "e.txt", [e("a", "A"), e("", "x")]),
    ("no change", "a\n", "e.txt", [e("a", "a")]),
    ("no change of several", "a\nb\n", "e.txt", [e("a", "a"), e("b", "b")]),
    ("missing of several", "a\nb\n", "e.txt", [e("a", "A"), e("c", "C")]),
    ("duplicate of several", "a\nb\nb\n", "e.txt", [e("a", "A"), e("b", "B")]),
    (
        "overlap reported in file order",
        "abcdef\n",
        "o.txt",
        [e("cde", "X"), e("abc", "Y")],
    ),
    ("astral characters", "\U0001f600 x\n\U0001f600 y\n", "u.txt", [e("y", "z")]),
    ("whitespace-only oldText", "a   \nb   \n", "w.txt", [e("   ", "!")]),
    ("old Mac line endings", "a\rb\r", "m.txt", [e("b", "B")]),
    ("path with spaces", "a\n", "dir/my file.txt", [e("a", "b")]),
    ("blank lines", "\n\n\na\n\n\n", "b.txt", [e("a\n", "")]),
]
prepare = [
    {"path": "f", "edits": json.dumps([e("a", "b")])},
    {"path": "f", "edits": json.dumps(e("a", "b"))},
    {"path": "f", "edits": e("a", "b")},
    {"path": "f", "edits": [e("a", "b")], "oldText": "c", "newText": "d"},
    {"path": "f", "edits": "not json"},
    {"path": "f", "edits": "[NaN]"},
    {"path": "f", "edits": "Infinity"},
    {"path": "f", "edits": "5"},
    {"path": "f", "edits": '{"oldText": "a"}'},
    {"path": "f", "edits": {"oldText": "a", "newText": "b", "extra": 1}},
    {"path": "f", "edits": "x", "oldText": "c", "newText": "d"},
    {"path": "f", "oldText": "c", "newText": "d"},
    {"path": "f", "edits": [], "oldText": "c", "newText": 1},
    {"path": "f", "edits": [e("a", "b")], "oldText": "c"},
    ["not", "an", "object"],
    None,
    "text",
]
rng = random.Random(33)
words = ["a", "b", "c", "x", "", "  ", "a ", "’q’"]
for k in range(48):
    n = rng.randint(1, 40)
    lines = [f"{rng.choice(words)}{i}" for i in range(n)]
    raw = "\n".join(lines) + ("\n" if rng.random() < 0.7 else "")
    picks = sorted(rng.sample(range(n), min(n, rng.randint(1, 3))))
    eds = []
    for i in picks:
        new = "\n".join(f"N{i}.{j}" for j in range(rng.randint(0, 3)))
        eds.append(e(lines[i], new))
    edits.append((f"random {k}", raw, "r.txt", eds))
patches = [
    ("p", "a\n", "a\n"),
    ("p", "", "a"),
    ("p", "a", ""),
    ("p", "a\n", ""),
    ("p", "", ""),
    ("p", "a\nb\nc", "a\nc"),
    ("p", "a\r\nb\r\nc\r\n", "a\r\nB\r\nc\r\n"),
    ("p", "a\nb", "a\nb\n"),
    ("p q/r", "x\n" * 20, "x\n" * 9 + "y\n" + "x\n" * 10),
]
json.dump(
    {
        "patches": [{"path": a, "old": b, "new": c} for a, b, c in patches]
        + [
            {
                "path": "c",
                "old": "1\n2\n3\n4\n5\n",
                "new": "1\n2\nX\n4\n5\n",
                "context": n,
            }
            for n in (0, 1)
        ],
        "edits": [
            {"name": n, "raw": r, "path": p, "edits": ed} for n, r, p, ed in edits
        ],
        "prepare": prepare,
    },
    sys.stdout,
    ensure_ascii=False,
    indent=1,
)
