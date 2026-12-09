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
SCRIPTS = sorted(
    path
    for path in (ROOT / "scripts").glob("durable_*_comparison.py")
    if re.search(r"^def configuration\(\):", path.read_text(), re.MULTILINE)
)


def test_comparison_scripts_with_a_configuration_are_discovered():
    names = {path.name for path in SCRIPTS}
    assert "durable_reporting_comparison.py" in names
    assert "durable_interrupted_comparison.py" in names


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda path: path.stem)
def test_comparison_manifest_configuration_agrees(path):
    spec = importlib.util.spec_from_file_location("configuration_" + path.stem, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.configuration()
