"""DE45a frozen parity inventory: the worksheet against the pin, plan and bridge."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/durable_parity_inventory.py"
spec = importlib.util.spec_from_file_location("parity_inventory_tests", SCRIPT)
assert spec and spec.loader
inv: Any = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inv)


def worksheet() -> dict[str, Any]:
    return json.loads(inv.WORKSHEET.read_text(encoding="utf-8"))


def docs() -> dict[str, Any]:
    return inv.load_docs(ROOT)


# A small synthetic pin with the syntax the real package uses.
PACKAGE = {
    "name": "@earendil-works/pi-durable",
    "version": "1.5.0",
    "exports": {
        ".": {"source": "./src/index.ts", "import": "./dist/index.js"},
        "./testing": {"source": "./src/testing/index.ts"},
        "./package.json": "./package.json",
    },
}
INDEX = """\
export type { WatchEnd, WatchHandle } from "@earendil-works/chord";
// export { commented } from "./gone.ts";
export { defineDoc, defineDocFamily } from "./documents.ts";
/* export { alsoGone } */
export {
\tConversationBusy, // trailing comment
\ttype CommitResult,
\tReadAfterWrite as RenamedRead,
} from "./errors.ts";
export { createSession } from "./session/session.ts";
export const ROOT_CONVERSATION_ID = 1;
export interface Session { readonly id: number }
export function helper(): string { return "export { notAnExport }"; }
"""
TESTING = """\
export { registerStorageConformance } from "./runner.ts";
export { createStorageConformance } from "./storage-conformance.ts";
export type { EnvConformanceCase } from "./types.ts";
"""
STORAGE = """\
function createCase(options: Options, name: string, test: Test): Case {
\treturn { name, run: () => options.withStorage(test) };
}
export function createStorageConformance(options: Options): readonly Case[] {
\treturn [
\t\tcreateCase(options, "reserves ID 1 for the root", async (storage) => {
\t\t\texpect(`${ROOT} {`).toBe("{");
\t\t}),
\t\tcreateCase(
\t\t\toptions,
\t\t\t"commits batches in order, each with its seq",
\t\t\tasync () => {},
\t\t),
\t];
}
"""
ENV = """\
export function createEnvConformance(options: Options): readonly Case[] {
\tconst symlinks = options.symlinks ?? true;
\tconst createCase = (name: string, test: Test, timeoutMs?: number): Case => ({ name, run: test });
\tconst watchCase = (name: string, test: Test): Case => createCase(name, test, 30_000);
\tconst cases: Case[] = [
\t\tcreateCase("binary reader reads byte ranges", async (env) => {
\t\t\tif (env) { "}"; }
\t\t}),
\t\twatchCase('watch stops reporting once stopped', async () => {}),
\t];
\tif (options.listFiles) {
\t\tcases.push(createCase("listFiles lists in name order", async () => {}));
\t}
\tif (symlinks) {
\t\tcases.push(
\t\t\tcreateCase("binary reader follows symlinks", async () => {
\t\t\t\tif (x) { y(); }
\t\t\t}),
\t\t);
\t}
\treturn cases;
}
"""
MEMORY_TEST = """\
import { registerStorageConformance } from "../src/testing/index.ts";
registerStorageConformance({ describe, expect, it }, "MemoryStorage", (use) => use(new MemoryStorage()));
registerStorageConformance(
\t{ describe, expect, it },
\t"MemoryStorage across reopen",
\tasync (use) => {},
);
"""
ENV_TEST = """\
registerEnvConformance(
\t{ describe, expect, it },
\t"NodeExecutionEnv conformance",
\tasync (use) => {},
\twindows ? { shell: [gitBash, "-c"], symlinks: false } : {},
);
"""


def synthetic_files() -> dict[str, str]:
    base = "packages/durable/"
    return {
        base + "package.json": json.dumps(PACKAGE),
        base + "src/index.ts": INDEX,
        base + "src/testing/index.ts": TESTING,
        base + "src/testing/storage-conformance.ts": STORAGE,
        base + "src/testing/env-conformance.ts": ENV,
        base + "test/memory-storage.test.ts": MEMORY_TEST,
        base + "test/env-node-conformance.test.ts": ENV_TEST,
        base + "test/helpers.ts": "export const x = 1;\n",
    }


def extract(files: dict[str, str]) -> dict[str, Any]:
    return inv.extract(lambda path: files[path].encode("utf-8"), sorted(files))


def classified(pinned: dict[str, Any]) -> dict[str, Any]:
    """A worksheet that classifies every pinned item of the synthetic pin."""
    exports = []
    for item in pinned["exports"]:
        if item["subpath"] == "./package.json":
            extra = {"disposition": "provenance", "p": ["P43"]}
        elif item["kind"] == "type":
            extra = {"disposition": "type", "p": ["P01"]}
        else:
            extra = {"disposition": "included", "p": ["P01"]}
        exports.append({**item, **extra})
    return {
        "reference": {
            "package": pinned["package"],
            "subpaths": pinned["subpaths"],
            "sources": pinned["sources"],
        },
        "exports": exports,
        "registrar_cases": [
            {**case, "disposition": "included", "p": ["P43"]}
            for case in pinned["registrar_cases"]
        ],
        "registrations": [
            {**reg, "disposition": "included", "p": ["P43"]}
            for reg in pinned["registrations"]
        ],
    }


# --- pinned source parsing ---------------------------------------------------


def test_exports_follow_named_reexports_kinds_and_renames_but_not_comments():
    names = {
        (item["name"], item["kind"], item["from"]) for item in inv.parse_exports(INDEX)
    }
    assert names == {
        ("WatchEnd", "type", "@earendil-works/chord"),
        ("WatchHandle", "type", "@earendil-works/chord"),
        ("defineDoc", "value", "./documents.ts"),
        ("defineDocFamily", "value", "./documents.ts"),
        ("ConversationBusy", "value", "./errors.ts"),
        ("CommitResult", "type", "./errors.ts"),
        ("RenamedRead", "value", "./errors.ts"),
        ("createSession", "value", "./session/session.ts"),
        ("ROOT_CONVERSATION_ID", "value", None),
        ("Session", "type", None),
        ("helper", "value", None),
    }


@pytest.mark.parametrize(
    "source",
    [
        'export * from "./all.ts";\n',
        'export * as ns from "./all.ts";\n',
        "export default function f() {}\n",
        "export = thing;\n",
        "export const a = 1, b = 2;\n",
    ],
)
def test_unsupported_export_forms_fail_closed(source):
    with pytest.raises(inv.InventoryError):
        inv.parse_exports(source)


def test_duplicate_export_in_one_module_is_rejected():
    with pytest.raises(inv.InventoryError, match="duplicate"):
        inv.parse_exports('export { a } from "./x.ts";\nexport const a = 1;\n')


def test_registrar_cases_keep_names_and_capability_guards():
    storage = inv.parse_cases(STORAGE, "storage")
    env = inv.parse_cases(ENV, "env")
    assert [(c["name"], c["guard"]) for c in storage] == [
        ("reserves ID 1 for the root", []),
        ("commits batches in order, each with its seq", []),
    ]
    assert [(c["name"], c["guard"]) for c in env] == [
        ("binary reader reads byte ranges", []),
        ("watch stops reporting once stopped", []),
        ("listFiles lists in name order", ["options.listFiles"]),
        ("binary reader follows symlinks", ["symlinks"]),
    ]


@pytest.mark.parametrize(
    "bad",
    [
        "createCase(options, `dynamic ${x}`, async () => {});",
        "createCase(options, label, async () => {});",
        'createCase("same", a);\ncreateCase("same", b);',
    ],
)
def test_dynamic_unknown_or_duplicate_case_names_fail_closed(bad):
    with pytest.raises(inv.InventoryError):
        inv.parse_cases(bad, "storage")


def test_registrations_are_found_in_test_files_only_with_literal_suites():
    found = inv.parse_registrations(MEMORY_TEST, "t.test.ts")
    assert [(r["registrar"], r["suite"]) for r in found] == [
        ("storage", "MemoryStorage"),
        ("storage", "MemoryStorage across reopen"),
    ]
    with pytest.raises(inv.InventoryError):
        inv.parse_registrations(
            "registerEnvConformance({ it }, suiteName, run);", "t.test.ts"
        )


def test_extract_reads_every_subpath_case_and_registration_with_hashes():
    pinned = extract(synthetic_files())
    assert pinned["package"] == {
        "name": "@earendil-works/pi-durable",
        "version": "1.5.0",
    }
    assert pinned["subpaths"] == {
        ".": "./src/index.ts",
        "./testing": "./src/testing/index.ts",
        "./package.json": None,
    }
    assert {
        "subpath": "./package.json",
        "name": "package.json",
        "kind": "metadata",
        "from": None,
    } in pinned["exports"]
    assert len(pinned["registrar_cases"]) == 6
    assert {(r["file"], r["suite"]) for r in pinned["registrations"]} == {
        ("packages/durable/test/memory-storage.test.ts", "MemoryStorage"),
        ("packages/durable/test/memory-storage.test.ts", "MemoryStorage across reopen"),
        (
            "packages/durable/test/env-node-conformance.test.ts",
            "NodeExecutionEnv conformance",
        ),
    }
    assert set(pinned["sources"]) == set(synthetic_files())
    assert inv.diff_pinned(classified(pinned), pinned) == []


# --- the worksheet against the pin -------------------------------------------


def test_missing_stale_changed_and_duplicate_exports_fail():
    pinned = extract(synthetic_files())
    sheet = classified(pinned)
    sheet["exports"] = [e for e in sheet["exports"] if e["name"] != "createSession"]
    sheet["exports"].append(copy.deepcopy(sheet["exports"][0]))
    sheet["exports"].append(
        {
            "subpath": ".",
            "name": "gone",
            "kind": "value",
            "from": None,
            "disposition": "included",
            "p": ["P01"],
        }
    )
    changed = next(e for e in sheet["exports"] if e["name"] == "helper")
    changed["kind"] = "type"
    problems = "\n".join(inv.diff_pinned(sheet, pinned))
    assert "missing export .:createSession" in problems
    assert "duplicate export .:WatchEnd" in problems
    assert "stale export .:gone" in problems
    assert "changed export .:helper" in problems


@pytest.mark.parametrize(
    "entry",
    [
        {"disposition": None},
        {"disposition": "included", "p": []},
        {"disposition": "included", "p": ["P44"]},
        {"disposition": "excluded", "p": [], "reason": ""},
        {"disposition": "provenance"},
        {"disposition": "type", "p": ["P01", "P01"]},
    ],
)
def test_unclassified_or_badly_classified_items_fail(entry):
    pinned = extract(synthetic_files())
    sheet = classified(pinned)
    target = next(e for e in sheet["exports"] if e["name"] == "helper")
    target.pop("p", None)
    target.update({k: v for k, v in entry.items() if v is not None})
    if entry.get("disposition") is None:
        target.pop("disposition")
    problems = inv.diff_pinned(sheet, pinned)
    assert any("export .:helper" in p for p in problems), problems


def test_value_export_cannot_hide_as_a_type_and_types_cannot_be_included():
    pinned = extract(synthetic_files())
    sheet = classified(pinned)
    target = next(e for e in sheet["exports"] if e["name"] == "helper")
    target["disposition"] = "type"
    assert any(
        "unclassified export .:helper" in p for p in inv.diff_pinned(sheet, pinned)
    )


def test_missing_duplicate_or_changed_registrar_items_fail():
    pinned = extract(synthetic_files())
    sheet = classified(pinned)
    sheet["registrar_cases"].pop()
    sheet["registrar_cases"][0]["guard"] = ["options.shell"]
    memory = next(r for r in sheet["registrations"] if r["suite"] == "MemoryStorage")
    sheet["registrations"].append(copy.deepcopy(memory))
    problems = "\n".join(inv.diff_pinned(sheet, pinned))
    assert "missing registrar case env:binary reader follows symlinks" in problems
    assert "changed registrar case storage:reserves ID 1 for the root" in problems
    assert (
        "duplicate registration storage:packages/durable/test/memory-storage.test.ts:MemoryStorage"
        in problems
    )


def test_pin_source_package_or_subpath_drift_fails():
    pinned = extract(synthetic_files())
    sheet = classified(pinned)
    files = synthetic_files()
    files["packages/durable/src/index.ts"] += "\n"
    package = dict(PACKAGE, version="1.5.1")
    files["packages/durable/package.json"] = json.dumps(package)
    problems = "\n".join(inv.diff_pinned(sheet, extract(files)))
    assert "source drift packages/durable/src/index.ts" in problems
    assert "package drift" in problems


# --- the worksheet against the plan, bridge, checklist and registry ----------


def test_committed_worksheet_matches_plan_bridge_checklist_and_registry():
    assert inv.check_docs(worksheet(), docs()) == []


def test_committed_worksheet_is_exact_over_p_and_u_ids():
    sheet = worksheet()
    assert [row["id"] for row in sheet["parity"]] == [f"P{n:02d}" for n in range(1, 44)]
    assert [row["id"] for row in sheet["bridge"]] == [f"U{n:02d}" for n in range(1, 62)]
    slices = {row["slice"] for row in sheet["parity"]}
    assert slices == {"DE45b", "DE45c", "DE45d", "DE45e", "DE45g"}


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda s: s["parity"].pop(6), "missing P ID P07"),
        (
            lambda s: s["parity"].append(copy.deepcopy(s["parity"][0])),
            "duplicate P ID P01",
        ),
        (
            lambda s: s["parity"].append(
                {"id": "P44", "slice": "DE45g", "evidence": []}
            ),
            "unknown P ID P44",
        ),
        (lambda s: s["parity"][0].update(slice="DE45c"), "P01 audit slice"),
        (lambda s: s["parity"][0]["evidence"].pop(), "P01 evidence"),
        (lambda s: s["bridge"].pop(), "missing U ID U61"),
        (
            lambda s: s["bridge"].append(copy.deepcopy(s["bridge"][3])),
            "duplicate U ID U04",
        ),
        (lambda s: s["bridge"][3].update(**{"class": "X"}), "U04 class"),
        (lambda s: s["bridge"][3].update(p=[]), "U04"),
        (lambda s: s["bridge"][9].update(reason=""), "U10"),
        (lambda s: s["bridge"][9].update(disposition="included"), "U10"),
        (
            lambda s: s["preregistration"]["d1"]["conversations"].__setitem__(2, 16),
            "preregistration digest",
        ),
    ],
)
def test_worksheet_mutations_against_documents_fail(mutate, expected):
    sheet = worksheet()
    mutate(sheet)
    problems = "\n".join(inv.check_docs(sheet, docs()))
    assert expected in problems


def test_bridge_p_ids_named_by_the_bridge_cannot_be_dropped():
    sheet = worksheet()
    u07 = next(row for row in sheet["bridge"] if row["id"] == "U07")
    u07["p"] = [p for p in u07["p"] if p != "P03"]
    assert any("U07" in p and "P03" in p for p in inv.check_docs(sheet, docs()))


def test_document_side_duplicates_and_missing_rows_fail():
    d = docs()
    d["plan"] = d["plan"].replace("| P07 |", "| P06 |", 1)
    d["coverage"]["rows"] = [r for r in d["coverage"]["rows"] if r["id"] != "P09"]
    d["spec"] = d["spec"].replace(
        "`test_owned_abort_cascade`", "`test_not_a_real_module`", 1
    )
    problems = "\n".join(inv.check_docs(worksheet(), d))
    assert "plan duplicate P06" in problems
    assert "plan missing P07" in problems
    assert "coverage registry missing P09" in problems
    assert "test_not_a_real_module" in problems


def test_committed_worksheet_classifies_every_export_case_and_registration():
    sheet = worksheet()
    assert inv.classification_problems(sheet) == []
    kinds = {e["subpath"] for e in sheet["exports"]}
    assert kinds == set(sheet["reference"]["subpaths"])
    assert len(sheet["reference"]["subpaths"]) == 19
    names = [c["name"] for c in sheet["registrar_cases"] if c["registrar"] == "storage"]
    assert len(names) == len(set(names)) == 32
    env = [c for c in sheet["registrar_cases"] if c["registrar"] == "env"]
    assert len(env) == 29


def test_module_pin_matches_the_reference_runner():
    other = importlib.util.spec_from_file_location(
        "pin_cross_check", ROOT / "scripts/durable_pi_comparison.py"
    )
    assert other and other.loader
    module = importlib.util.module_from_spec(other)
    other.loader.exec_module(module)
    assert (inv.PIN, inv.TREE) == (module.PIN, module.TREE)
    assert worksheet()["reference"]["commit"] == inv.PIN
    assert worksheet()["reference"]["tree"] == inv.TREE


# --- command line ------------------------------------------------------------


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), *args],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_cli_check_passes_on_the_committed_worksheet():
    result = run_cli("check")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "documents: OK" in result.stdout


def test_cli_refuses_a_source_checkout_without_the_exact_pin(tmp_path):
    repo = tmp_path / "pi"
    repo.mkdir()
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
    }
    for command in (
        ["git", "init", "-q"],
        [
            "git",
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "x",
        ],
    ):
        subprocess.run(command, cwd=repo, env=env, check=True, timeout=60)
    result = run_cli("check", "--pi-source", str(repo))
    assert result.returncode == 2
    assert "pin" in result.stderr.lower()


GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo,
        env=GIT_ENV,
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    ).stdout.strip()


def git_repo(tmp_path: Path, files: dict[str, str]) -> tuple[Path, str, str]:
    repo = tmp_path / "pi"
    for path, text in files.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
    }
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
    for command in (
        ["git", "init", "-q"],
        [*git, "add", "-A"],
        [*git, "commit", "-q", "-m", "x"],
    ):
        subprocess.run(command, cwd=repo, env=env, check=True, timeout=60)

    def rev(ref: str) -> str:
        return subprocess.run(
            ["git", "rev-parse", ref],
            cwd=repo,
            env=env,
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        ).stdout.strip()

    return repo, rev("HEAD"), rev("HEAD^{tree}")


def test_git_reader_reads_the_exact_commit_and_refuses_another_tree(tmp_path):
    files = synthetic_files()
    repo, commit, tree = git_repo(tmp_path, files)
    read, paths = inv.git_reader(repo, commit, tree)
    pinned = inv.extract(read, paths)
    assert pinned == extract(files)
    with pytest.raises(inv.InventoryError, match="pin"):
        inv.git_reader(repo, commit, "0" * 40)


def test_cli_reports_a_worksheet_problem_as_exit_one(tmp_path):
    sheet = worksheet()
    sheet["parity"].pop(6)
    path = tmp_path / "sheet.json"
    path.write_text(json.dumps(sheet), encoding="utf-8")
    result = run_cli("check", "--worksheet", str(path))
    assert result.returncode == 1, result.stdout + result.stderr
    assert "missing P ID P07" in result.stdout


def test_git_reader_ignores_replacement_objects(tmp_path):
    files = synthetic_files()
    repo, commit, tree = git_repo(tmp_path, files)
    path = "packages/durable/src/index.ts"
    original = git(repo, "rev-parse", f"HEAD:{path}")
    (repo / "other.ts").write_text("export const swapped = 1;\n", encoding="utf-8")
    other = git(repo, "hash-object", "-w", "other.ts")
    git(repo, "replace", original, other)
    assert "swapped" in git(repo, "show", f"HEAD:{path}")
    read, paths = inv.git_reader(repo, commit, tree)
    assert read(path).decode() == files[path]
    assert inv.extract(read, paths) == extract(files)


def test_pinned_hashes_cover_raw_bytes_including_crlf(tmp_path):
    files = synthetic_files()
    files["packages/durable/src/testing/index.ts"] = TESTING.replace("\n", "\r\n")
    repo, commit, tree = git_repo(tmp_path, files)
    read, paths = inv.git_reader(repo, commit, tree)
    pinned = inv.extract(read, paths)
    raw = (repo / "packages/durable/src/testing/index.ts").read_bytes()
    assert b"\r\n" in raw
    expected = hashlib.sha256(raw).hexdigest()
    assert pinned["sources"]["packages/durable/src/testing/index.ts"] == expected


@pytest.mark.parametrize(
    ("group", "disposition"),
    [("registrar_cases", "type"), ("registrations", "provenance")],
)
def test_executable_registrar_items_cannot_be_typed_or_provenance(group, disposition):
    pinned = extract(synthetic_files())
    sheet = classified(pinned)
    sheet[group][0]["disposition"] = disposition
    assert any("unclassified" in p for p in inv.diff_pinned(sheet, pinned))


def test_default_check_reports_empty_and_duplicate_groups_without_the_pin():
    sheet = worksheet()
    sheet["exports"] = []
    sheet["registrar_cases"].append(copy.deepcopy(sheet["registrar_cases"][0]))
    problems = "\n".join(inv.classification_problems(sheet))
    assert "worksheet has no exports" in problems
    assert "duplicate registrar case storage:" in problems


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s.pop("registrations"),
        lambda s: s["exports"][0].update(kind="function"),
        lambda s: s["parity"].append("P44"),
        lambda s: s.pop("preregistration"),
    ],
)
def test_malformed_worksheet_is_invalid_input_exit_two(tmp_path, mutate):
    sheet = worksheet()
    mutate(sheet)
    with pytest.raises(inv.InventoryError):
        inv.validate_worksheet(sheet)
    path = tmp_path / "sheet.json"
    path.write_text(json.dumps(sheet), encoding="utf-8")
    result = run_cli("check", "--worksheet", str(path))
    assert result.returncode == 2, result.stdout + result.stderr


def test_export_tokens_after_other_code_on_a_line_are_checked():
    with pytest.raises(inv.InventoryError):
        inv.parse_exports("export const a = 1; export default 2;\n")
    items = inv.parse_exports("const x = 1; export { x };\n")
    assert [i["name"] for i in items] == ["x"]


@pytest.mark.parametrize(
    "bad",
    [
        'createCase(options, "prefix" + suffix, async () => {});',
        "createCase(`a` + b, async () => {});",
    ],
)
def test_concatenated_case_names_are_refused(bad):
    body = "export function f(options) {\n\treturn [\n\t\t" + bad + "\n\t];\n}\n"
    with pytest.raises(inv.InventoryError, match="literal"):
        inv.parse_cases(body, "storage")


def test_concatenated_suite_names_are_refused():
    with pytest.raises(inv.InventoryError, match="literal"):
        inv.parse_registrations(
            'registerEnvConformance({ it }, "Env " + kind, run);', "t.test.ts"
        )


@pytest.mark.parametrize(
    "guarded",
    [
        'if (options.listFiles) cases.push(createCase("a", t));',
        'if (x) {\n} else {\n\tcases.push(createCase("a", t));\n}',
        'cases.push(...(options.shell ? [createCase("a", t)] : []));',
        'options.listFiles && cases.push(createCase("a", t));',
        'for (const x of y) {\n\tcases.push(createCase("a", t));\n}',
        'y.forEach((x) => {\n\tcases.push(createCase("a", t));\n});',
    ],
)
def test_unsupported_guard_forms_around_a_case_are_refused(guarded):
    body = (
        "export function createEnvConformance(options: O): readonly C[] {\n"
        "\tconst cases: C[] = [];\n\t" + guarded + "\n\treturn cases;\n}\n"
    )
    with pytest.raises(inv.InventoryError, match="unsupported"):
        inv.parse_cases(body, "env")


def test_nested_braced_guards_are_recorded_outermost_first():
    body = (
        "export function createEnvConformance(options: O): readonly C[] {\n"
        "\tconst cases: C[] = [];\n"
        "\tif (symlinks) {\n\t\tif (options.listFiles) {\n"
        '\t\t\tcases.push(createCase("a", t));\n\t\t}\n\t}\n'
        "\treturn cases;\n}\n"
    )
    cases = inv.parse_cases(body, "env")
    assert cases[0]["guard"] == ["symlinks", "options.listFiles"]


@pytest.mark.parametrize(
    ("uid", "p", "expected"),
    [
        ("U60", ["P01"], "U60 must be the union of U20, U40, U43, U45"),
        ("U60", "superset", "U60 must be the union of U20, U40, U43, U45"),
        ("U01", ["P13"], "U01 drops bridge obligations P07, P21"),
        ("U18", ["P29"], "U18 drops bridge obligations P43"),
    ],
)
def test_inherited_and_derived_bridge_obligations_are_exact(uid, p, expected):
    sheet = worksheet()
    row = next(row for row in sheet["bridge"] if row["id"] == uid)
    row["p"] = sorted({*row["p"], "P43"}) if p == "superset" else p
    assert expected in "\n".join(inv.check_docs(sheet, docs()))


def test_multi_declarator_after_a_nested_semicolon_is_refused():
    with pytest.raises(inv.InventoryError, match="multi-declarator"):
        inv.parse_exports("export const a = () => { return 1; }, b = 2;\n")
    items = inv.parse_exports(
        "export const a = () => { return 1; };\nexport const b = 2;\n"
    )
    assert [i["name"] for i in items] == ["a", "b"]


def test_forwarded_names_are_accepted_only_inside_the_watch_case_wrapper():
    body = (
        "export function createEnvConformance(options: O): readonly C[] {\n"
        '\tconst name = "hidden";\n'
        "\tconst cases: C[] = [];\n"
        "\tcases.push(createCase(name, t));\n"
        "\treturn cases;\n}\n"
    )
    with pytest.raises(inv.InventoryError, match="literal"):
        inv.parse_cases(body, "env")


@pytest.mark.parametrize(
    "construct",
    [
        'while (cases.push(createCase("x", t))) {}',
        'cases.push(createCase("x", t) && alternate);',
        'cases.push(createCase("x", t)) || other();',
        'return [createCase("x", t) && alternate];',
    ],
)
def test_cases_inside_larger_expressions_are_refused(construct):
    body = (
        "export function createEnvConformance(options: O): readonly C[] {\n"
        "\tconst cases: C[] = [];\n\t" + construct + "\n\treturn cases;\n}\n"
    )
    with pytest.raises(inv.InventoryError, match="unsupported"):
        inv.parse_cases(body, "env")


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("| DE45b | P01–P13, P29.", "| DE45b | P01–P13, P29, P01, P44."),
    ],
)
def test_worker_order_duplicates_and_unknown_ids_fail(change, expected):
    d = docs()
    assert change in d["spec"]
    d["spec"] = d["spec"].replace(change, expected, 1)
    problems = "\n".join(inv.check_docs(worksheet(), d))
    assert "worker order assigns P01 twice" in problems
    assert "worker order names unknown P44" in problems


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s["exports"][0].update(disposition=[]),
        lambda s: s["bridge"][0].update(p="P07"),
        lambda s: s["parity"][0].update(evidence=["test_x", 3]),
        lambda s: s["registrar_cases"][0].update(guard="symlinks"),
    ],
)
def test_malformed_field_shapes_are_invalid_input(tmp_path, mutate):
    sheet = worksheet()
    mutate(sheet)
    path = tmp_path / "sheet.json"
    path.write_text(json.dumps(sheet), encoding="utf-8")
    result = run_cli("check", "--worksheet", str(path))
    assert result.returncode == 2, result.stdout + result.stderr
    assert "Traceback" not in result.stderr


def test_sigkill_recovery_never_uses_the_in_process_memory_backend():
    protocol = worksheet()["preregistration"]["process_protocol"]
    assert "memory" in protocol["comparison_backends"]
    assert "memory" not in protocol["kill_backends"]


def test_regex_after_a_control_condition_keeps_bracket_depth():
    with pytest.raises(inv.InventoryError, match="multi-declarator"):
        inv.parse_exports("export const a = () => { if (x) /[};]/.test(x); }, b = 2;\n")
    items = inv.parse_exports("export const a = (f(x) / 2);\nexport const b = 1;\n")
    assert [i["name"] for i in items] == ["a", "b"]


@pytest.mark.parametrize(
    "construct",
    [
        'if (x) while (y) {\n\t\tcases.push(createCase("loop", t));\n\t}',
        'cases.push(createCase("x", t)), other();',
        'if (a || b) {\n\t\tcases.push(createCase("x", t));\n\t}',
    ],
)
def test_control_flow_in_guards_and_comma_statements_are_refused(construct):
    body = (
        "export function createEnvConformance(options: O): readonly C[] {\n"
        "\tconst cases: C[] = [];\n\t" + construct + "\n\treturn cases;\n}\n"
    )
    with pytest.raises(inv.InventoryError, match="unsupported"):
        inv.parse_cases(body, "env")


@pytest.mark.parametrize(
    "wrapper",
    [
        "const watchCase = (name: string, test: T): C => createCase(name, test) && alt;",
        "const watchCase = (name: string, test: T): C => alt(createCase(name, test));",
        "const other = (name: string, test: T): C => createCase(name, test);",
    ],
)
def test_only_the_exact_watch_case_wrapper_may_forward_names(wrapper):
    body = (
        "export function createEnvConformance(options: O): readonly C[] {\n"
        f"\t{wrapper}\n"
        '\treturn [watchCase("w", t)];\n}\n'
    )
    with pytest.raises(inv.InventoryError):
        inv.parse_cases(body, "env")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s["reference"].update(sources=None),
        lambda s: s["reference"].update(subpaths=[]),
        lambda s: s.update(preregistration=[]),
    ],
)
def test_malformed_reference_or_preregistration_is_invalid_input(tmp_path, mutate):
    sheet = worksheet()
    mutate(sheet)
    with pytest.raises(inv.InventoryError):
        inv.validate_worksheet(sheet)
    path = tmp_path / "sheet.json"
    path.write_text(json.dumps(sheet), encoding="utf-8")
    result = run_cli("check", "--worksheet", str(path))
    assert result.returncode == 2, result.stdout + result.stderr


def test_reversed_worker_order_range_is_reported():
    d = docs()
    d["spec"] = d["spec"].replace(
        "| DE45b | P01–P13, P29.", "| DE45b | P01–P13, P29, P99–P01.", 1
    )
    problems = "\n".join(inv.check_docs(worksheet(), d))
    assert "worker order names unknown P99–P01" in problems


def test_member_named_like_a_keyword_is_division_not_a_regex():
    items = inv.parse_exports("obj.if(x) / 2;\nexport const b = 8 / 2;\n")
    assert [i["name"] for i in items] == ["b"]


@pytest.mark.parametrize(
    "construct",
    [
        'if (false) other(), cases.push(createCase("x", t));',
        'if (false) {\n\t\tcases.push(createCase("x", t));\n\t}',
        'if (0) {\n\t\tcases.push(createCase("x", t));\n\t}',
        'if (options.listFiles && true) {\n\t\tcases.push(createCase("x", t));\n\t}',
    ],
)
def test_comma_operators_and_literal_guards_are_refused(construct):
    body = (
        "export function createEnvConformance(options: O): readonly C[] {\n"
        "\tconst cases: C[] = [];\n\t" + construct + "\n\treturn cases;\n}\n"
    )
    with pytest.raises(inv.InventoryError):
        inv.parse_cases(body, "env")


def test_wrapper_without_annotation_or_timeout_is_refused():
    body = (
        "export function createEnvConformance(options: O): readonly C[] {\n"
        "\tconst watchCase = (name: string, test: T) => createCase(name, test);\n"
        '\treturn [watchCase("w", t)];\n}\n'
    )
    with pytest.raises(inv.InventoryError, match="literal"):
        inv.parse_cases(body, "env")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s["reference"]["package"].update(name=["x"], version=True),
        lambda s: s.update(preregistration={"d1": []}),
        lambda s: s["preregistration"].update(d1={"rule": []}),
        lambda s: s["preregistration"]["cuts"].append("before-admission"),
    ],
)
def test_malformed_package_or_preregistration_sections_exit_two(tmp_path, mutate):
    sheet = worksheet()
    mutate(sheet)
    path = tmp_path / "sheet.json"
    path.write_text(json.dumps(sheet), encoding="utf-8")
    result = run_cli("check", "--worksheet", str(path))
    assert result.returncode == 2, result.stdout + result.stderr


def test_member_keyword_with_space_or_comment_is_division():
    source = "obj. /* c */ if(x) / 2;\nexport const hidden = 1;\n/x/.test(x);\n"
    assert [i["name"] for i in inv.parse_exports(source)] == ["hidden"]


@pytest.mark.parametrize("condition", ["new.target", "this.flag", "a.b.c"])
def test_guards_accept_only_capability_options_and_flags(condition):
    body = (
        "export function createEnvConformance(options: O): readonly C[] {\n"
        "\tconst cases: C[] = [];\n"
        f'\tif ({condition}) {{\n\t\tcases.push(createCase("x", t));\n\t}}\n'
        "\treturn cases;\n}\n"
    )
    with pytest.raises(inv.InventoryError):
        inv.parse_cases(body, "env")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda s: s["preregistration"]["d1"].update(workloads=[123]),
        lambda s: s["preregistration"].update(cuts=[{}]),
        lambda s: s["preregistration"]["budgets"].update(relative={}),
        lambda s: s["preregistration"]["d1"]["rule"].update(min_median_gain="25%"),
    ],
)
def test_malformed_preregistration_contents_exit_two(tmp_path, mutate):
    sheet = worksheet()
    mutate(sheet)
    with pytest.raises(inv.InventoryError):
        inv.validate_worksheet(sheet)
    path = tmp_path / "sheet.json"
    path.write_text(json.dumps(sheet), encoding="utf-8")
    assert run_cli("check", "--worksheet", str(path)).returncode == 2


def test_member_keyword_after_long_whitespace_is_still_division():
    source = "export const a = obj." + " " * 80 + "if(x) / 2, b = 8 / 2;\n"
    with pytest.raises(inv.InventoryError, match="multi-declarator"):
        inv.parse_exports(source)


@pytest.mark.parametrize(
    ("workload", "field"),
    [
        ("DE03d1", "seed_or_read_max_s"),
        ("DE28f", "history_tokens"),
        ("progress-output", "base_chunks"),
    ],
)
def test_budget_workloads_need_their_frozen_fields(workload, field):
    sheet = worksheet()
    target = next(
        w
        for w in sheet["preregistration"]["budgets"]["workloads"]
        if w["id"] == workload
    )
    del target[field]
    with pytest.raises(inv.InventoryError, match="structure"):
        inv.validate_worksheet(sheet)


@pytest.mark.parametrize(
    ("workload", "field"),
    [
        ("U18-U19", "after_retention_expiry_and_close"),
        ("DE28f", "relevant_view_decodes_per_entry_per_mount"),
    ],
)
def test_every_frozen_budget_field_is_required(workload, field):
    sheet = worksheet()
    workloads = sheet["preregistration"]["budgets"]["workloads"]
    del next(w for w in workloads if w["id"] == workload)[field]
    with pytest.raises(inv.InventoryError, match="structure"):
        inv.validate_worksheet(sheet)


def test_member_named_return_is_not_a_regex_keyword():
    with pytest.raises(inv.InventoryError, match="multi-declarator"):
        inv.parse_exports("export const a = obj.return / 2, b = 8 / 2;\n")


def test_preregistration_structure_pin_matches_the_worksheet():
    sheet = worksheet()
    inv.validate_worksheet(sheet)
    sheet["preregistration"]["d1"]["conversations"][0] = 2
    inv.validate_worksheet(
        sheet
    )  # a changed value is a digest finding, not invalid input


def test_spread_before_keyword_still_starts_a_regex():
    source = "export const a = [...typeof /[(]/], b = 8 / 2;\n"
    with pytest.raises(inv.InventoryError, match="multi-declarator"):
        inv.parse_exports(source)


@pytest.mark.parametrize(
    ("section", "index", "renamed"),
    [
        ("budgets", 0, "DE27f"),
        ("d1", 1, "one-tool"),
        ("cuts", 4, "wasi"),
    ],
)
def test_renamed_preregistered_ids_are_invalid(section, index, renamed):
    sheet = worksheet()
    prereg = sheet["preregistration"]
    items = prereg["cuts"] if section == "cuts" else prereg[section]["workloads"]
    items[index]["id"] = renamed
    with pytest.raises(inv.InventoryError, match="structure"):
        inv.validate_worksheet(sheet)


def test_spread_identifier_named_like_a_keyword_is_division():
    source = "const of = 4;\nexport const a = { ...of / 2 };\nexport const b = 8 / 2;\n"
    assert [item["name"] for item in inv.parse_exports(source)] == ["a", "b"]


@pytest.mark.parametrize("bad", [{"bad": "x"}, 7, "\ud800"])
def test_malformed_cut_id_is_invalid_input(tmp_path, bad):
    sheet = worksheet()
    sheet["preregistration"]["cuts"][0]["id"] = bad
    with pytest.raises(inv.InventoryError):
        inv.validate_worksheet(sheet)
    path = tmp_path / "sheet.json"
    path.write_text(json.dumps(sheet), encoding="utf-8")
    assert run_cli("check", "--worksheet", str(path)).returncode == 2


def test_worksheet_that_is_not_utf8_is_invalid_input(tmp_path):
    path = tmp_path / "sheet.json"
    path.write_bytes(b'{"schema_version": 1, "note": "\xff"}')
    assert run_cli("check", "--worksheet", str(path)).returncode == 2
