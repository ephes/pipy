"""DE45a frozen parity inventory: diff the worksheet against the pin and documents.

The worksheet ``tests/fixtures/durable/parity-inventory-v1.json`` classifies
every export of the pinned ``@earendil-works/pi-durable`` package, every case
of its storage/env conformance registrars and every registration of those
registrars in the pinned package tests. It lists P01-P43 once each with the
DE45 audit slice and evidence modules, U01-U61 once each with the bridge class,
and the preregistered DE45 workloads, cuts, projections and budgets.

``check`` compares the worksheet with the plan matrix, the release 1.5 bridge,
the DE45 checklist and worker order, the DE01 coverage registry and the
preregistration digest recorded in the DE45 spec. ``check --pi-source`` also
reads the exact pin through read-only ``git show`` and diffs its exports,
registrar cases and registrations. Missing, duplicate, stale, changed or
unclassified items fail. Exit codes: 0 match, 1 problems found, 2 invalid input
or an unavailable pin.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
WORKSHEET = ROOT / "tests/fixtures/durable/parity-inventory-v1.json"
PIN = "f9a26365568127461c47a07a37dcb42c140a3ac5"
TREE = "b7734e15f2c1a10846284f77034a2214746a4da6"
PACKAGE_DIR = "packages/durable/"
TEST_DIRS = ("packages/durable/test/", "packages/durable/test-workers/")
REGISTRAR_SOURCES = {
    "storage": "packages/durable/src/testing/storage-conformance.ts",
    "env": "packages/durable/src/testing/env-conformance.ts",
}
REGISTRARS = {
    "registerStorageConformance": "storage",
    "registerEnvConformance": "env",
}
PLAN = "docs/specs/2026-10-19-durable-execution-plan.md"
BRIDGE = "docs/specs/2026-11-03-durable-release-1.5-bridge.md"
SPEC = "docs/specs/2026-12-09-durable-de45-slices.md"
COVERAGE = "tests/fixtures/durable/coverage.json"
P_IDS = tuple(f"P{n:02d}" for n in range(1, 44))
U_IDS = tuple(f"U{n:02d}" for n in range(1, 62))
AUDIT_SLICES = ("DE45b", "DE45c", "DE45d", "DE45e", "DE45g")
DISPOSITIONS = {"included", "type", "excluded", "provenance"}
# U60 is the union of the rows it names (spec decision 5).
BRIDGE_DERIVED = {"U60": ("U20", "U40", "U43", "U45")}
KIND_DISPOSITIONS = {
    "value": {"included", "excluded"},
    "type": {"type", "excluded"},
    "metadata": {"provenance"},
    "executable": {"included", "excluded"},
}
DIGEST_LINE = re.compile(r"Preregistration digest: `sha256:([0-9a-f]{64})`")

Reader = Callable[[str], bytes]


class InventoryError(Exception):
    """Invalid input: unparsable pinned source, unavailable pin or bad worksheet."""


# --- TypeScript lexing ---------------------------------------------------------


def _blank(text: str) -> str:
    return "".join("\n" if ch == "\n" else " " for ch in text)


_REGEX_KEYWORDS = (
    "return",
    "typeof",
    "case",
    "do",
    "else",
    "in",
    "of",
    "void",
    "yield",
    "await",
)
_UNARY_KEYWORDS = ("typeof", "void", "yield", "await")


def _regex_allowed(tail: str, keyword_paren: bool) -> bool:
    """Whether a ``/`` after the emitted code starts a regular expression literal.

    After ``)`` it does only when that parenthesis closed the condition of a
    control keyword (``if (x) /re/.test(y)``).
    """
    tail = tail.rstrip()
    if tail.endswith(")"):
        return keyword_paren
    if not tail or tail[-1] in "(,=:[!&|?{};+-*%<>~^":
        return True
    word = re.search(r"[A-Za-z_$][\w$]*$", tail)
    if word is None or word.group(0) not in _REGEX_KEYWORDS:
        return False
    before = tail[: word.start()].rstrip()
    if before.endswith("..."):  # a spread operand: only a unary keyword precedes /re/
        return word.group(0) in _UNARY_KEYWORDS
    return not before.endswith(".")  # not ``obj.return``


class _Lexer:
    """Blank comments (``code``) and also literal contents (``mask``)."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.i = 0
        self.code: list[str] = []
        self.mask: list[str] = []
        # Open template literals: the brace depth of the current ${...}
        # substitution of each, or -1 while inside the literal text.
        self.templates: list[int] = []
        # Whether each open parenthesis follows a control keyword, and whether
        # the most recently closed one did.
        self.parens: list[bool] = []
        self.keyword_paren = False
        self.tail = ""

    def emit(self, end: int, masked: str | None = None, blank: bool = False) -> None:
        chunk = self.text[self.i : end]
        self.code.append(_blank(chunk) if blank else chunk)
        self.mask.append(masked if masked is not None else self.code[-1])
        self.i = end
        # The recent code with every run of whitespace (and so every blanked
        # comment) collapsed to one space, whatever its length.
        piece = self.code[-1]
        if piece.strip():
            self.tail = (self.tail + piece)[-64:]
        elif not self.tail.endswith(" "):
            self.tail = (self.tail + " ")[-64:]

    def run(self) -> tuple[str, str]:
        while self.i < len(self.text):
            if self.templates and self.templates[-1] == -1:
                self.template_text()
            else:
                self.token()
        if self.templates:
            raise InventoryError("unterminated template literal")
        return "".join(self.code), "".join(self.mask)

    def template_text(self) -> None:
        text, i = self.text, self.i
        if text[i] == "\\":
            self.emit(i + 2, _blank(text[i : i + 2]))
        elif text[i] == "`":
            self.templates.pop()
            self.emit(i + 1)
        elif text.startswith("${", i):
            self.templates[-1] = 0
            self.emit(i + 2)
        else:
            self.emit(i + 1, _blank(text[i]))

    def token(self) -> None:
        text, i = self.text, self.i
        ch = text[i]
        if text.startswith("//", i):
            end = text.find("\n", i)
            self.emit(len(text) if end == -1 else end, blank=True)
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end == -1:
                raise InventoryError("unterminated block comment")
            self.emit(end + 2, blank=True)
        elif ch in "\"'":
            end = self.scan(i + 1, ch, "string literal")
            self.emit(end + 1, ch + _blank(text[i + 1 : end]) + ch)
        elif ch == "/" and _regex_allowed(self.tail, self.keyword_paren):
            end = self.scan(i + 1, "/", "regular expression")
            flags = end + 1
            while flags < len(text) and text[flags].isalpha():
                flags += 1
            self.emit(flags, "/" + _blank(text[i + 1 : end]) + text[end:flags])
        elif ch == "`":
            self.templates.append(-1)
            self.emit(i + 1)
        else:
            self.substitution_brace(ch)
            self.track_paren(ch)
            self.emit(i + 1)

    def track_paren(self, ch: str) -> None:
        if ch == "(":
            tail = self.tail
            keyword = re.search(r"(?<![\w$])(?:if|while|for|with)\s*$", tail)
            # Comments are blanked, so whitespace covers them; a member access
            # such as ``obj. if(x)`` is a call, not a control condition.
            before = tail[: keyword.start()].rstrip() if keyword else ""
            self.parens.append(keyword is not None and not before.endswith("."))
        elif ch == ")":
            self.keyword_paren = self.parens.pop() if self.parens else False

    def scan(self, j: int, close: str, what: str) -> int:
        """Index of the unescaped ``close`` on this line (regex classes skipped)."""
        text = self.text
        in_class = False
        while j < len(text) and (in_class or text[j] != close):
            if text[j] == "\n":
                break
            if text[j] == "\\":
                j += 1
            elif close == "/" and text[j] in "[]":
                in_class = text[j] == "["
            j += 1
        if j >= len(text) or text[j] != close:
            raise InventoryError(f"unterminated {what}")
        return j

    def substitution_brace(self, ch: str) -> None:
        if not self.templates:
            return
        if ch == "{":
            self.templates[-1] += 1
        elif ch == "}":
            self.templates[-1] = (
                -1 if self.templates[-1] == 0 else self.templates[-1] - 1
            )


def lex(text: str) -> tuple[str, str]:
    """Return (code, mask), both the length of ``text``.

    ``code`` has comments blanked. ``mask`` additionally blanks the contents of
    string, template and regular expression literals, so braces and keywords
    inside literals never count as syntax. Template substitutions stay code.
    """
    return _Lexer(text).run()


def _literal(code: str, mask: str, start: int) -> tuple[str, int] | None:
    """A plain string literal starting at ``start`` (whitespace skipped)."""
    while start < len(mask) and mask[start].isspace():
        start += 1
    if start >= len(mask) or mask[start] not in "\"'`":
        return None
    quote = mask[start]
    end = mask.find(quote, start + 1)
    if end == -1:
        raise InventoryError("unterminated literal")
    raw = code[start + 1 : end]
    if quote == "`" and "${" in raw:
        raise InventoryError(f"dynamic name {raw!r}")
    return _unescape(raw), end + 1


def _argument_literal(code: str, mask: str, start: int) -> str | None:
    """A literal that is the whole call argument (followed by ``,`` or ``)``)."""
    literal = _literal(code, mask, start)
    if literal is None:
        return None
    rest = re.compile(r"\s*([,)])").match(mask, literal[1])
    if rest is None:
        snippet = " ".join(code[start : literal[1] + 20].split())
        raise InventoryError(f"name is not a plain literal: {snippet!r}")
    return literal[0]


_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0"}


def _unescape(raw: str) -> str:
    out = []
    index = 0
    while index < len(raw):
        ch = raw[index]
        if ch == "\\" and index + 1 < len(raw):
            following = raw[index + 1]
            if following in "uxX":
                raise InventoryError(f"unsupported escape in {raw!r}")
            out.append(_ESCAPES.get(following, following))
            index += 2
        else:
            out.append(ch)
            index += 1
    return "".join(out)


def _close(mask: str, start: int, open_ch: str, close_ch: str) -> int:
    depth = 0
    for index in range(start, len(mask)):
        if mask[index] == open_ch:
            depth += 1
        elif mask[index] == close_ch:
            depth -= 1
            if depth == 0:
                return index
    raise InventoryError(f"unbalanced {open_ch}")


# --- exports -----------------------------------------------------------------

_EXPORT = re.compile(r"\bexport\b")
_BRACES = re.compile(
    r"export\s+(type\s+)?\{([^}]*)\}\s*(?:from\s*([\"'])([^\"']+)\3)?\s*;"
)
_DECLARATION = re.compile(
    r"export\s+(?:declare\s+)?(?:abstract\s+)?(?:async\s+)?"
    r"(function\*?|class|const|let|var|interface|type|enum|namespace)\s+"
    r"([A-Za-z_$][\w$]*)"
)
_NAME = re.compile(r"[A-Za-z_$][\w$]*")


def _specifiers(braces: re.Match[str]) -> list[dict[str, Any]]:
    items = []
    for raw in braces.group(2).split(","):
        part = " ".join(raw.split())
        if not part:
            continue
        typed = bool(braces.group(1)) or part.startswith("type ")
        name = part.removeprefix("type ").split(" as ")[-1].strip()
        if not _NAME.fullmatch(name) or name == "default":
            raise InventoryError(f"unsupported export specifier {part!r}")
        kind = "type" if typed else "value"
        items.append({"name": name, "kind": kind, "from": braces.group(4)})
    return items


def _single_declarator(mask: str, start: int, name: str) -> None:
    """Refuse ``export const a = ..., b = ...`` up to the top-level ``;``."""
    depth = 0
    for ch in mask[start:]:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif depth == 0 and ch == ";":
            return
        elif depth == 0 and ch == ",":
            raise InventoryError(f"multi-declarator export {name!r}")


def _unique(items: list[dict[str, Any]], label: str) -> list[dict[str, Any]]:
    seen = Counter(item["name"] for item in items)
    duplicates = sorted(name for name, count in seen.items() if count > 1)
    if duplicates:
        raise InventoryError(f"duplicate {label} {duplicates[0]!r}")
    return items


def parse_exports(text: str) -> list[dict[str, Any]]:
    """Named exports of one module: name, kind (value/type) and re-export source.

    Every ``export`` token outside comments and literals must start a named
    export: ``export *``, default exports, ``export =`` and multi-declarator
    exports are refused, so a form the inventory cannot enumerate fails rather
    than hides names.
    """
    code, mask = lex(text)
    items: list[dict[str, Any]] = []
    for statement in _EXPORT.finditer(mask):
        start = statement.start()
        braces = _BRACES.match(code, start)
        if braces:
            items.extend(_specifiers(braces))
            continue
        declaration = _DECLARATION.match(code, start)
        if declaration is None:
            snippet = " ".join(code[start : start + 60].split())
            raise InventoryError(f"unsupported export form {snippet!r}")
        keyword, name = declaration.groups()
        if keyword in {"const", "let", "var"}:
            _single_declarator(mask, declaration.end(), name)
        kind = "type" if keyword in {"interface", "type"} else "value"
        items.append({"name": name, "kind": kind, "from": None})
    return _unique(items, "export")


# --- registrar cases and registrations ------------------------------------------

_CASE_CALL = re.compile(r"\b(createCase|watchCase)\s*\(")
# Guard operands are a capability option (``options.listFiles``) or a local
# capability flag (``symlinks``); literals, meta-properties and other paths refuse.
_RESERVED = "true|false|null|undefined|new|this|import|super|void|typeof|in|of"
_OPERAND = rf"!?(?:options\.[A-Za-z_$][\w$]*|(?!(?:{_RESERVED})\b)[A-Za-z_$][\w$]*)"
_GUARD = re.compile(rf"if\s*\(\s*({_OPERAND}(?:\s*&&\s*{_OPERAND})*)\s*\)")
_CALLEE = re.compile(r"[\w$]+(?:\.[\w$]+)*")
_KEYWORDS = {"if", "while", "for", "switch", "return", "typeof", "await", "catch", "do"}
_WRAPPER = re.compile(
    r"const watchCase = \(name: string, test: [\w$]+\): [\w$]+ => "
    r"createCase\(name, test, [\d_]+\)"
)
_ARRAY_START = re.compile(
    r"(?:return|(?:const|let)\s+[\w$]+(?:\s*:\s*[^=]+?)?\s*=)?", re.S
)
_BODY = re.compile(r"(?:export\s+)?function\s+[\w$]+\s*\(.*", re.S)


def _opener(mask: str, close: int) -> int:
    pairs = {")": "(", "]": "[", "}": "{"}
    depth = 0
    for index in range(close, -1, -1):
        if mask[index] in pairs:
            depth += 1
        elif mask[index] in "([{":
            depth -= 1
            if depth == 0:
                return index
    raise InventoryError("unbalanced brackets")


def _segment(code: str, mask: str, end: int) -> tuple[str, int]:
    """The statement text before ``end`` at its bracket level and its opener."""
    index = end - 1
    start = None
    comma = False
    while index >= 0:
        ch = mask[index]
        if ch in ")]":
            index = _opener(mask, index) - 1
        elif ch == "}":
            start = start if start is not None else index + 1
            index = _opener(mask, index) - 1
        elif ch in "([{":
            begin = start if start is not None else index + 1
            if comma and ch == "{":
                raise InventoryError("comma operator at statement level")
            return " ".join(code[begin:end].split()), index
        else:
            if ch in ";," and start is None:
                start = index + 1
                comma = ch == ","
            index -= 1
    begin = start if start is not None else 0
    if comma:
        raise InventoryError("comma operator at statement level")
    return " ".join(code[begin:end].split()), -1


_ENDS = {"(": ",)", "[": ",]", "{": ";}"}


def _alone(code: str, mask: str, close: int, container: str) -> None:
    """The element ending at ``close`` must end its argument or statement.

    In a call or array the next token is ``,`` or the closer; in a block it is
    ``;`` or ``}``, so a statement-level comma operator refuses.
    """
    rest = re.compile(r"\s*(\S)").match(mask, close + 1)
    if rest is None or rest.group(1) not in _ENDS[container]:
        snippet = " ".join(code[close + 1 : close + 40].split())
        raise InventoryError(f"case call in an unsupported expression: {snippet!r}")


def _case_guard(code: str, mask: str, position: int) -> list[str]:
    """Capability guards of a case call: only braced ``if`` blocks are accepted.

    Walk outwards from the call to the enclosing top-level function body. Each
    level must be a plain call argument, an array literal, or a braced ``if``
    block, and each element must stand alone in its argument or statement: an
    ``else`` block, unbraced ``if``, loop, callback, ternary or logical
    operator refuses.
    """
    guards: list[str] = []
    text, opener = _segment(code, mask, position)
    if text or opener < 0:
        raise InventoryError(f"case call in an unsupported expression: {text!r}")
    call_close = _close(mask, mask.index("(", position), "(", ")")
    _alone(code, mask, call_close, mask[opener])
    while True:
        text, outer = _segment(code, mask, opener)
        kind = mask[opener]
        container = mask[outer] if outer >= 0 else "{"
        if kind == "(" and _CALLEE.fullmatch(text) and text not in _KEYWORDS:
            _alone(code, mask, _close(mask, opener, "(", ")"), container)
        elif kind == "[" and _ARRAY_START.fullmatch(text):
            _alone(code, mask, _close(mask, opener, "[", "]"), container)
        elif kind == "{" and (guard := _GUARD.fullmatch(text)):
            guards.insert(0, " ".join(guard.group(1).split()))
        elif kind == "{" and outer < 0 and _BODY.fullmatch(text):
            return guards
        else:
            raise InventoryError(f"case call under an unsupported construct: {text!r}")
        if outer < 0:
            raise InventoryError("case call outside any function body")
        opener = outer


def _is_wrapper(code: str, mask: str, start: int) -> bool:
    """``const watchCase = (name: string, test: T): C => createCase(name, test, N);``"""
    before, opener = _segment(code, mask, start)
    close = _close(mask, mask.index("(", start), "(", ")")
    after = re.compile(r"\s*;").match(mask, close + 1)
    call = " ".join(code[start : close + 1].split())
    return (
        opener >= 0
        and mask[opener] == "{"
        and after is not None
        and _WRAPPER.fullmatch(f"{before} {call}") is not None
    )


def parse_cases(text: str, registrar: str) -> list[dict[str, Any]]:
    """Case names of a conformance registrar with their capability guards."""
    code, mask = lex(text)
    cases: list[dict[str, Any]] = []
    for match in _CASE_CALL.finditer(mask):
        before = mask[max(0, match.start() - 12) : match.start()]
        if re.search(r"(function|const)\s+$", before):
            continue  # the helper's own definition
        position = match.end()
        options = re.compile(r"\s*options\s*,").match(mask, position)
        if options:
            position = options.end()
        name = _argument_literal(code, mask, position)
        if name is None:
            if match.group(1) == "createCase" and _is_wrapper(
                code, mask, match.start()
            ):
                continue  # the watchCase wrapper forwarding its own name
            snippet = " ".join(code[match.start() : match.start() + 60].split())
            raise InventoryError(f"case without a literal name: {snippet!r}")
        guard = _case_guard(code, mask, match.start())
        cases.append({"registrar": registrar, "name": name, "guard": guard})
    return _unique(cases, f"{registrar} case")


_REGISTRATION = re.compile(
    r"\b(registerStorageConformance|registerEnvConformance)\s*\("
)


def parse_registrations(text: str, file: str) -> list[dict[str, Any]]:
    """Calls of a conformance registrar with their literal suite names."""
    code, mask = lex(text)
    found: list[dict[str, Any]] = []
    for match in _REGISTRATION.finditer(mask):
        position = match.end()
        while position < len(mask) and mask[position].isspace():
            position += 1
        if position >= len(mask) or mask[position] != "{":
            raise InventoryError(f"{file}: registration without a runner object")
        position = _close(mask, position, "{", "}") + 1
        comma = re.compile(r"\s*,").match(mask, position)
        if comma is None:
            raise InventoryError(f"{file}: malformed registration")
        suite = _argument_literal(code, mask, comma.end())
        if suite is None:
            raise InventoryError(f"{file}: registration without a literal suite name")
        found.append(
            {"registrar": REGISTRARS[match.group(1)], "file": file, "suite": suite}
        )
    return found


# --- pinned extraction -------------------------------------------------------------


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class _Pin:
    """Reads pinned files once each and records their sha256."""

    def __init__(self, read: Reader) -> None:
        self.read = read
        self.sources: dict[str, str] = {}

    def load(self, path: str) -> str:
        try:
            data = self.read(path)
        except (KeyError, OSError) as error:
            raise InventoryError(f"pinned file unavailable: {path}") from error
        self.sources[path] = sha256(data)
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise InventoryError(f"pinned file is not UTF-8: {path}") from error


def _subpath_source(subpath: str, target: Any) -> str | None:
    if subpath == "./package.json":
        if target != "./package.json":
            raise InventoryError("unexpected ./package.json export target")
        return None
    if not isinstance(target, dict) or not isinstance(target.get("source"), str):
        raise InventoryError(f"export {subpath} has no source condition")
    source: str = target["source"]
    if not source.startswith("./src/") or ".." in source:
        raise InventoryError(f"export {subpath} source outside src: {source}")
    return source


def _package(pin: _Pin) -> dict[str, Any]:
    try:
        package = json.loads(pin.load(PACKAGE_DIR + "package.json"))
    except json.JSONDecodeError as error:
        raise InventoryError("pinned package.json is not JSON") from error
    if not isinstance(package, dict) or not isinstance(package.get("exports"), dict):
        raise InventoryError("pinned package.json has no exports map")
    return package


def extract(read: Reader, files: Iterable[str]) -> dict[str, Any]:
    """The pinned inventory read through ``read`` (repository-relative paths)."""
    pin = _Pin(read)
    package = _package(pin)
    subpaths: dict[str, str | None] = {}
    exports: list[dict[str, Any]] = []
    for subpath, target in package["exports"].items():
        source = subpaths[subpath] = _subpath_source(subpath, target)
        if source is None:
            metadata = {"name": "package.json", "kind": "metadata", "from": None}
            exports.append({"subpath": subpath, **metadata})
            continue
        for item in parse_exports(pin.load(PACKAGE_DIR + source[2:])):
            exports.append({"subpath": subpath, **item})
    cases: list[dict[str, Any]] = []
    for registrar, path in REGISTRAR_SOURCES.items():
        cases.extend(parse_cases(pin.load(path), registrar))
    registrations: list[dict[str, Any]] = []
    for path in sorted(files):
        if path.startswith(TEST_DIRS) and path.endswith(".ts"):
            registrations.extend(parse_registrations(pin.load(path), path))
    keys = Counter(_registration_key(r) for r in registrations)
    duplicates = [key for key, count in keys.items() if count > 1]
    if duplicates:
        raise InventoryError(f"duplicate pinned registration {duplicates[0]}")
    return {
        "package": {"name": package.get("name"), "version": package.get("version")},
        "subpaths": subpaths,
        "exports": exports,
        "registrar_cases": cases,
        "registrations": registrations,
        "sources": dict(sorted(pin.sources.items())),
    }


def _git(source: Path, *args: str) -> bytes:
    """Run git on raw bytes, with replacement objects disabled."""
    env = {**os.environ, "GIT_NO_REPLACE_OBJECTS": "1"}
    env.pop("GIT_DIR", None)
    try:
        result = subprocess.run(
            ["git", "--no-replace-objects", "-C", str(source), *args],
            capture_output=True,
            env=env,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise InventoryError(f"git {args[0]} failed: {error}") from error
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", "replace").strip()
        raise InventoryError(f"git {args[0]} failed: {message}")
    return bytes(result.stdout)


def git_reader(
    source: Path, commit: str = PIN, tree: str = TREE
) -> tuple[Reader, list[str]]:
    """Read-only access to one exact commit of a checkout (no checkout, no build).

    Replacement refs are ignored, so the blobs read are the ones the commit and
    tree identities name.
    """
    try:
        resolved = _git(
            source, "rev-parse", "--verify", "--quiet", commit + "^{commit}"
        )
        resolved_tree = _git(
            source, "rev-parse", "--verify", "--quiet", commit + "^{tree}"
        )
    except InventoryError as error:
        raise InventoryError(f"pin {commit} unavailable in {source}") from error
    found = (resolved.decode().strip(), resolved_tree.decode().strip())
    if found != (commit, tree):
        raise InventoryError(f"pin mismatch: {found[0]} / {found[1]}")
    listing = _git(
        source, "ls-tree", "-r", "-z", "--name-only", commit, "--", *TEST_DIRS
    )
    files = [name.decode("utf-8") for name in listing.split(b"\0") if name]

    def read(path: str) -> bytes:
        return _git(source, "show", f"{commit}:{path}")

    return read, files


# --- worksheet classification and pinned diff ---------------------------------------


def _classification(item: dict[str, Any], kind: str | None = None) -> str | None:
    """Why an item is unclassified, or None when its classification is valid."""
    disposition = item.get("disposition")
    p = item.get("p")
    if disposition not in DISPOSITIONS:
        return "no disposition"
    if (
        not isinstance(p, list)
        or any(x not in P_IDS for x in p)
        or len(set(p)) != len(p)
    ):
        return "P IDs must be distinct P01-P43"
    if disposition in {"included", "type", "provenance"} and not p:
        return f"{disposition} needs P IDs"
    if disposition == "excluded":
        reason = item.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            return "excluded needs a reason"
    if kind is not None:
        allowed = KIND_DISPOSITIONS[kind]
        if disposition not in allowed:
            return f"{disposition} is not a {kind} disposition"
    return None


def _export_key(item: dict[str, Any]) -> str:
    return f"{item.get('subpath')}:{item.get('name')}"


def _case_key(item: dict[str, Any]) -> str:
    return f"{item.get('registrar')}:{item.get('name')}"


def _registration_key(item: dict[str, Any]) -> str:
    return f"{item.get('registrar')}:{item.get('file')}:{item.get('suite')}"


GROUPS = (
    ("exports", "export", _export_key, ("kind", "from")),
    ("registrar_cases", "registrar case", _case_key, ("guard",)),
    ("registrations", "registration", _registration_key, ()),
)


def classification_problems(worksheet: dict[str, Any]) -> list[str]:
    """Empty groups, duplicate keys and unclassified items, without the pin."""
    problems: list[str] = []
    for group, label, key, _ in GROUPS:
        items = worksheet[group]
        if not items:
            problems.append(f"worksheet has no {group}")
        counts = Counter(key(item) for item in items)
        problems += [
            f"duplicate {label} {k}" for k, c in sorted(counts.items()) if c > 1
        ]
        for item in items:
            kind = item["kind"] if group == "exports" else "executable"
            why = _classification(item, kind)
            if why:
                problems.append(f"unclassified {label} {key(item)}: {why}")
    return problems


def diff_pinned(worksheet: dict[str, Any], pinned: dict[str, Any]) -> list[str]:
    """Missing, duplicate, stale, changed or unclassified items against the pin."""
    validate_worksheet(worksheet, PINNED_GROUPS)
    problems: list[str] = []
    reference = worksheet["reference"]
    if reference.get("package") != pinned["package"]:
        problems.append(f"package drift: {pinned['package']}")
    if reference.get("subpaths") != pinned["subpaths"]:
        problems.append("subpath drift: the package exports map changed")
    recorded = reference.get("sources", {})
    for path in sorted(set(recorded) | set(pinned["sources"])):
        if recorded.get(path) != pinned["sources"].get(path):
            problems.append(f"source drift {path}")
    for group, label, key, fields in GROUPS:
        by_key = {key(item): item for item in worksheet[group]}
        pinned_by_key = {key(item): item for item in pinned[group]}
        for name in pinned_by_key.keys() - by_key.keys():
            problems.append(f"missing {label} {name}")
        for name in by_key.keys() - pinned_by_key.keys():
            problems.append(f"stale {label} {name}")
        for name in by_key.keys() & pinned_by_key.keys():
            if any(by_key[name].get(f) != pinned_by_key[name].get(f) for f in fields):
                problems.append(f"changed {label} {name}")
    problems.extend(classification_problems(worksheet))
    return sorted(problems)


_SCHEMA: dict[str, dict[str, type]] = {
    "exports": {"subpath": str, "name": str, "kind": str},
    "registrar_cases": {"registrar": str, "name": str, "guard": list},
    "registrations": {"registrar": str, "file": str, "suite": str},
    "parity": {"id": str, "slice": str, "evidence": list},
    "bridge": {"id": str, "class": str},
}


_OPTIONAL: dict[str, tuple[type, type | None]] = {
    "disposition": (str, None),
    "reason": (str, None),
    "note": (str, None),
    "p": (list, str),
    "evidence": (list, str),
    "guard": (list, str),
    "from": (str, None),
}


def _typed(value: Any, kinds: tuple[type, type | None]) -> bool:
    outer, inner = kinds
    if outer is str and value is None:
        return True  # a local export's "from"
    if not isinstance(value, outer):
        return False
    if inner is None:
        return True
    return isinstance(value, list) and all(isinstance(x, inner) for x in value)


PINNED_GROUPS = ("exports", "registrar_cases", "registrations")


def validate_worksheet(value: Any, groups: Iterable[str] = tuple(_SCHEMA)) -> None:
    """Refuse a malformed worksheet as invalid input (exit 2), not as findings."""
    if not isinstance(value, dict):
        raise InventoryError("worksheet is not an object")
    try:
        canonical(value).encode()
    except UnicodeEncodeError as error:
        raise InventoryError("worksheet text is not valid Unicode") from error
    _validate_reference(value.get("reference"))
    if "parity" in groups:
        _validate_preregistration(value.get("preregistration"))
    for group in groups:
        fields = _SCHEMA[group]
        items = value.get(group)
        if not isinstance(items, list):
            raise InventoryError(f"worksheet group {group} must be a list")
        for item in items:
            _validate_item(group, fields, item)


def preregistration_structure(value: Any) -> Any:
    """Every key and value type of the preregistration, without the values.

    Identifiers (``id`` fields) stay in: a renamed or duplicated workload or
    cut changes the structure, not only the digest.
    """
    if isinstance(value, dict):
        return {
            key: item
            if key == "id" and isinstance(item, str)
            else preregistration_structure(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [preregistration_structure(item) for item in value]
    if isinstance(value, bool) or value is None:
        return type(value).__name__
    if isinstance(value, (int, float)):
        return "number"
    return type(value).__name__


# The frozen structure of the preregistration: a missing, added or retyped field
# (or list element) is invalid input, while a changed value is a digest finding.
PREREGISTRATION_STRUCTURE = (
    "0cf75a4f13d8c1f456e3d16a6193706e2dce7cdb22e0c69ab2c9b679fae12deb"
)


def _validate_preregistration(value: Any) -> None:
    if not isinstance(value, dict):
        raise InventoryError("worksheet has no preregistration object")
    structure = hashlib.sha256(canonical(preregistration_structure(value)).encode())
    if structure.hexdigest() != PREREGISTRATION_STRUCTURE:
        raise InventoryError(
            "worksheet preregistration structure differs from the frozen one"
        )


def _validate_reference(reference: Any) -> None:
    if not isinstance(reference, dict):
        raise InventoryError("worksheet has no reference object")
    sources = reference.get("sources")
    subpaths = reference.get("subpaths")
    package = reference.get("package")
    if (
        not isinstance(package, dict)
        or not all(isinstance(package.get(k), str) for k in ("name", "version"))
        or not isinstance(sources, dict)
        or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in sources.items()
        )
        or not isinstance(subpaths, dict)
        or not all(isinstance(v, (str, type(None))) for v in subpaths.values())
    ):
        raise InventoryError("worksheet reference needs package, subpaths and sources")


def _validate_item(group: str, fields: dict[str, type], item: Any) -> None:
    if not isinstance(item, dict) or any(
        not isinstance(item.get(f), t) for f, t in fields.items()
    ):
        raise InventoryError(f"malformed {group} item {item!r:.120}")
    for field, kinds in _OPTIONAL.items():
        if field in item and not _typed(item[field], kinds):
            raise InventoryError(f"malformed {field} in {group} item {item!r:.120}")
    if group == "exports" and item["kind"] not in {"value", "type", "metadata"}:
        raise InventoryError(f"unknown export kind {item['kind']!r}")


# --- documents -----------------------------------------------------------------------


def load_docs(root: Path) -> dict[str, Any]:
    try:
        return {
            "plan": (root / PLAN).read_text(encoding="utf-8"),
            "bridge": (root / BRIDGE).read_text(encoding="utf-8"),
            "spec": (root / SPEC).read_text(encoding="utf-8"),
            "coverage": json.loads((root / COVERAGE).read_text(encoding="utf-8")),
            "tests": {path.stem for path in (root / "tests/durable").glob("test_*.py")},
        }
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InventoryError(f"documents unavailable: {error}") from error


def _table_ids(text: str, prefix: str) -> list[str]:
    return re.findall(rf"(?m)^\| ({prefix}\d\d) \|", text)


def _exact(label: str, found: list[str], expected: Iterable[str]) -> list[str]:
    problems: list[str] = []
    counts = Counter(found)
    problems.extend(
        f"{label} duplicate {x}" for x, c in sorted(counts.items()) if c > 1
    )
    problems.extend(f"{label} missing {x}" for x in expected if x not in counts)
    problems.extend(f"{label} unknown {x}" for x in sorted(set(counts) - set(expected)))
    return problems


def _expand(text: str) -> list[str]:
    ids: list[str] = []
    for first, last in re.findall(r"P(\d\d)(?:[–-]P(\d\d))?", text):
        if last and int(last) < int(first):
            ids.append(f"P{first}–P{last}")  # a reversed range is never valid
        ids.extend(f"P{n:02d}" for n in range(int(first), int(last or first) + 1))
    return ids


def bridge_rows(text: str) -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    for line in text.splitlines():
        match = re.match(r"^\| (U\d\d) \|", line)
        if not match:
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split(" | ")]
        if len(cells) != 5:
            raise InventoryError(f"bridge row {match.group(1)} has {len(cells)} cells")
        rows[match.group(1)] = {
            "class": cells[3],
            "p": sorted(set(re.findall(r"P\d\d", cells[4]))),
        }
    return rows


def checklist(spec: str) -> dict[str, list[str]]:
    rows: dict[str, list[str]] = {}
    for line in spec.splitlines():
        match = re.match(r"^\| (P\d\d) \|", line)
        if match:
            cells = line.strip().strip("|").split(" | ")
            rows[match.group(1)] = sorted(
                set(re.findall(r"`(test_[a-z0-9_]+)`", cells[-1]))
            )
    return rows


def worker_order(spec: str) -> tuple[dict[str, str], list[str]]:
    """P ID to DE45 audit slice, and problems with the worker order itself."""
    owners: dict[str, str] = {}
    problems: list[str] = []
    for line in spec.splitlines():
        match = re.match(r"^\| (DE45[a-h]) \| ([^|]*)\|", line)
        if match and match.group(1) in AUDIT_SLICES:
            first = match.group(2).split(".")[0]
            for p in _expand(first):
                if p not in P_IDS:
                    problems.append(f"worker order names unknown {p}")
                elif p in owners:
                    problems.append(f"worker order assigns {p} twice")
                else:
                    owners[p] = match.group(1)
    return owners, problems


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def preregistration_digest(worksheet: dict[str, Any]) -> str:
    return hashlib.sha256(
        canonical(worksheet.get("preregistration")).encode()
    ).hexdigest()


def _worksheet_ids(
    label: str, rows: list[dict[str, Any]], expected: tuple[str, ...]
) -> list[str]:
    counts = Counter(str(row.get("id")) for row in rows)
    problems = [f"duplicate {label} {x}" for x, c in sorted(counts.items()) if c > 1]
    problems += [f"missing {label} {x}" for x in expected if x not in counts]
    problems += [f"unknown {label} {x}" for x in sorted(set(counts) - set(expected))]
    return problems


def _check_parity(worksheet: dict[str, Any], docs: dict[str, Any]) -> list[str]:
    parity = worksheet.get("parity", [])
    problems = _worksheet_ids("P ID", parity, P_IDS)
    owners, order_problems = worker_order(docs["spec"])
    problems += order_problems
    problems += [
        f"worker order leaves {p} without an audit slice"
        for p in P_IDS
        if p not in owners
    ]
    stems = checklist(docs["spec"])
    for row in parity:
        pid = row.get("id")
        if pid not in P_IDS:
            continue
        if row.get("slice") != owners.get(pid):
            problems.append(
                f"{pid} audit slice {row.get('slice')} is not {owners.get(pid)}"
            )
        if sorted(row.get("evidence", [])) != stems.get(pid, []):
            problems.append(f"{pid} evidence differs from the DE45 checklist")
        problems += [
            f"{pid} evidence module tests/durable/{stem}.py is missing"
            for stem in stems.get(pid, [])
            if stem not in docs["tests"]
        ]
    return problems


def _check_bridge_row(row: dict[str, Any], expected: dict[str, Any]) -> list[str]:
    uid = row.get("id")
    problems: list[str] = []
    if row.get("class") != expected["class"]:
        problems.append(f"{uid} class differs from the bridge: {expected['class']}")
    excluded_only = expected["class"].startswith("X") and not re.search(
        r"\b[ARV]:", expected["class"]
    )
    why = _classification(row)
    if why:
        problems.append(f"unclassified {uid}: {why}")
    elif excluded_only and row.get("disposition") != "excluded":
        problems.append(f"{uid} is bridge class X and must be excluded")
    elif not excluded_only and row.get("disposition") != "included":
        problems.append(f"{uid} is in scope and must be included")
    dropped = sorted(set(expected["p"]) - set(row.get("p") or []))
    if dropped:
        problems.append(f"{uid} drops bridge obligations {', '.join(dropped)}")
    return problems


def _check_bridge(worksheet: dict[str, Any], docs: dict[str, Any]) -> list[str]:
    bridge = bridge_rows(docs["bridge"])
    rows = worksheet.get("bridge", [])
    problems = _worksheet_ids("U ID", rows, U_IDS)
    by_id = {row["id"]: row for row in rows}
    for row in rows:
        if row["id"] in bridge:
            problems += _check_bridge_row(row, bridge[row["id"]])
    for uid, owners in BRIDGE_DERIVED.items():
        union = {p for owner in owners for p in by_id.get(owner, {}).get("p") or []}
        if set(by_id.get(uid, {}).get("p") or []) != union:
            names = ", ".join(owners)
            problems.append(f"{uid} must be the union of {names}: {sorted(union)}")
    return problems


def check_docs(worksheet: dict[str, Any], docs: dict[str, Any]) -> list[str]:
    """The worksheet against the plan, bridge, DE45 spec and coverage registry."""
    validate_worksheet(worksheet)
    problems: list[str] = []
    if worksheet.get("schema_version") != 1:
        problems.append("worksheet schema_version must be 1")
    reference = worksheet.get("reference", {})
    if (reference.get("commit"), reference.get("tree")) != (PIN, TREE):
        problems.append("worksheet pin differs from the reference runner pin")
    coverage = [
        r["id"] for r in docs["coverage"]["rows"] if re.fullmatch(r"P\d\d", r["id"])
    ]
    problems += _exact("plan", _table_ids(docs["plan"], "P"), P_IDS)
    problems += _exact("DE45 checklist", _table_ids(docs["spec"], "P"), P_IDS)
    problems += _exact("coverage registry", coverage, P_IDS)
    problems += _exact("bridge", _table_ids(docs["bridge"], "U"), U_IDS)
    problems += _check_parity(worksheet, docs)
    problems += _check_bridge(worksheet, docs)
    match = DIGEST_LINE.search(docs["spec"])
    if match is None:
        problems.append("DE45 spec records no preregistration digest")
    elif match.group(1) != preregistration_digest(worksheet):
        problems.append("preregistration digest differs from the DE45 spec")
    return problems


# --- command line -----------------------------------------------------------------------


def load_worksheet(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InventoryError(f"worksheet unavailable: {error}") from error
    validate_worksheet(value)
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="diff the worksheet (and the pin)")
    check.add_argument("--worksheet", type=Path, default=WORKSHEET)
    check.add_argument("--pi-source", type=Path, help="checkout containing the pin")
    dump = commands.add_parser("extract", help="print the pinned inventory as JSON")
    dump.add_argument("--pi-source", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "extract":
            read, files = git_reader(args.pi_source)
            print(json.dumps(extract(read, files), indent=1, ensure_ascii=False))
            return 0
        worksheet = load_worksheet(args.worksheet)
        problems = check_docs(worksheet, load_docs(ROOT))
        print(f"documents: {'OK' if not problems else f'{len(problems)} problem(s)'}")
        if args.pi_source is not None:
            read, files = git_reader(args.pi_source)
            pinned = diff_pinned(worksheet, extract(read, files))
            print(
                f"pin {PIN[:12]}: {'OK' if not pinned else f'{len(pinned)} problem(s)'}"
            )
            problems += pinned
        else:
            problems += classification_problems(worksheet)
    except (InventoryError, UnicodeError) as error:  # undecodable input is invalid
        print(f"invalid: {error}", file=sys.stderr)
        return 2
    for problem in problems:
        print(problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
