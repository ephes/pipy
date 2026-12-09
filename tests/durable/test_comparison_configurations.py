"""Every comparison manifest still agrees with the script that declares it.

A comparison script's ``configuration()`` checks its manifest's identity, hash
pins and ``comparison_scope`` against the script's declared values, then walks
its parent chain. The reference runner calls it before any Pi or native run, so
drift there only surfaces when the runner runs. This calls it for every script
that has one, so a declared scope, closure or parent that moves without its
manifest fails here.
"""

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
# A top-level ``configuration()`` with or without a return annotation.
DEFINITION = re.compile(r"^def configuration\(\)\s*(?:->[^:]+)?:", re.MULTILINE)
SCRIPTS = sorted(
    path
    for path in (ROOT / "scripts").glob("durable_*_comparison.py")
    if DEFINITION.search(path.read_text())
)


def test_comparison_scripts_with_a_configuration_are_discovered():
    names = {path.name for path in SCRIPTS}
    assert "durable_reporting_comparison.py" in names
    assert "durable_interrupted_comparison.py" in names
    # Annotated definitions count too.
    assert "durable_session_checkpoints_comparison.py" in names
    # Nothing that defines a top-level configuration is skipped.
    defined = {
        path.name
        for path in (ROOT / "scripts").glob("durable_*_comparison.py")
        if "\ndef configuration(" in "\n" + path.read_text()
    }
    assert names == defined


@pytest.mark.parametrize(
    "line", ["def configuration():", "def configuration() -> dict[str, Any]:"]
)
def test_definition_matches_annotated_and_plain_forms(line):
    assert DEFINITION.search("x = 1\n" + line + "\n")


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda path: path.stem)
def test_comparison_manifest_configuration_agrees(path):
    spec = importlib.util.spec_from_file_location("configuration_" + path.stem, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.configuration()
