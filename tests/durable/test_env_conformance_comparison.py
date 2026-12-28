"""DE32b7: Pi's ``createEnvConformance`` against the native cases, case by case.

Phase ``env-conformance-suite-v1``. The committed capture
``tests/fixtures/durable/env-conformance-suite-v1.expected.json`` (rerun over the
pinned reference by ``scripts/durable_env_conformance_comparison.py``) holds
Pi durable 1.12.0's case inventory (``createEnvConformance`` with symbolic
links and listing on, in Pi's order, with each case's timeout) and the
outcome of every case Pi registers for ``NodeExecutionEnv`` in
``env-node-conformance.test.ts`` on POSIX, once with the default watcher and
once polling every 100 ms. Here the native port of each case
(``env_conformance.py``) runs on :class:`LocalExecutionEnv` (polling every
100 ms) and on the fake remote, and its outcome is compared with Pi's.

Declared differences:

* **Listing.** ``NodeExecutionEnv`` has no ``listFiles`` (the capture
  records ``listFiles: false``), so Pi registers the five listing cases for
  no Node environment and the capture has no Node outcome for them. Every
  native adapter implements ``list_files`` (DE32b decision 45), so they run
  here and must pass; their Pi side is the inventory (names, order) and the
  pinned source of ``testing/env-conformance.ts``.
* **Watch modes.** The native adapters only poll (decision 39); each watch
  case is compared with both Pi registrations, which pass in both modes.
* **Timeouts.** Pi gives a watch case 30 s and waits up to 3 s per step; the
  native cases wait up to ``WATCH_WAIT`` per step (decision 9's port).
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from env_conformance import ConformanceOptions, cases, list_cases

from pipy_harness.native.durable.env.local import LocalExecutionEnv
from pipy_harness.native.durable.env.local_watch import LocalWatchOptions
from pipy_harness.native.durable.env.remote import FakeRemote
from pipy_harness.native.durable.env.types import ExecutionEnv, FileSystem

EXPECTED_PATH = (
    Path(__file__).resolve().parents[1]
    / "fixtures/durable/env-conformance-suite-v1.expected.json"
)
EXPECTED: dict[str, Any] = json.loads(EXPECTED_PATH.read_text())
FAST_WATCH = LocalWatchOptions(poll_interval_ms=100)
ADAPTERS = ("local", "remote")


def _symlink(env: FileSystem, target: str, link: str) -> None:
    os.symlink(target, os.path.join(env.cwd, link))


OPTIONS = ConformanceOptions(symlink=_symlink)
REGISTERED = cases(OPTIONS)
LISTING = list_cases(OPTIONS)
NATIVE = {**REGISTERED, **LISTING}


def pi_outcomes(name: str) -> list[object]:
    """The outcome of the case in each Pi registration that has it."""
    found = []
    for run in EXPECTED["runs"].values():
        for case in run["cases"]:
            if case["name"] == name:
                found.append(case["outcome"])
    return found


def _no_global_excludes(patch: pytest.MonkeyPatch, home: Path) -> None:
    """No global git excludes file for the listing cases: the walk reads
    ``HOME`` and ``XDG_CONFIG_HOME`` (the remote at its start)."""
    patch.setenv("HOME", str(home))
    patch.setenv("XDG_CONFIG_HOME", str(home / ".config"))


@pytest.fixture(scope="module")
def remote(tmp_path_factory: pytest.TempPathFactory) -> Iterator[FakeRemote]:
    home = tmp_path_factory.mktemp("remote-home")
    with pytest.MonkeyPatch.context() as patch:
        _no_global_excludes(patch, home)
        server = FakeRemote.start()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    _no_global_excludes(monkeypatch, tmp_path / "home")
    path = tmp_path / "cwd"
    path.mkdir()
    return path.resolve()


@pytest.fixture(params=ADAPTERS)
def env(request: pytest.FixtureRequest, root: Path) -> Iterator[ExecutionEnv]:
    """A fresh environment whose ``cwd`` is an empty writable directory (Pi's
    ``withEnv``)."""
    if request.param == "local":
        yield LocalExecutionEnv(cwd=str(root), watch=FAST_WATCH)
        return
    server: FakeRemote = request.getfixturevalue("remote")
    environment = server.env(cwd=str(root), watch=FAST_WATCH)
    try:
        yield environment
    finally:
        environment.cleanup()


# -- the inventory -------------------------------------------------------------


def test_the_native_cases_are_pis_inventory():
    """Every case Pi declares has a native port with its name, and no native
    case is missing from Pi; Pi registers exactly the non-listing cases
    for ``NodeExecutionEnv``; the watch cases are the ones Pi gives 30 s."""
    inventory = [case["name"] for case in EXPECTED["inventory"]]
    assert len(inventory) == len(set(inventory)) == 29
    assert set(inventory) == set(NATIVE)
    assert not set(REGISTERED) & set(LISTING)
    for run in EXPECTED["runs"].values():
        registered = [case["name"] for case in run["cases"]]
        assert set(registered) == set(REGISTERED)
        assert registered == [n for n in inventory if n in REGISTERED]
    slow = {c["name"] for c in EXPECTED["inventory"] if c["timeoutMs"] is not None}
    assert {c["timeoutMs"] for c in EXPECTED["inventory"]} == {None, 30_000}
    assert slow == {name for name in NATIVE if name.startswith("watch ")}


def test_pi_passes_every_case_it_registers_on_node():
    """Pi's two POSIX registrations: the default watcher and polling every
    100 ms; ``NodeExecutionEnv`` implements no ``listFiles``."""
    runs = EXPECTED["runs"]
    assert set(runs) == {"node", "node-polling"}
    assert runs["node"]["watch"] is None
    assert runs["node-polling"]["watch"] == {"mode": "polling", "pollIntervalMs": 100}
    for run in runs.values():
        assert run["listFiles"] is False
        assert [case["outcome"] for case in run["cases"]] == ["passed"] * 24


# -- case by case ----------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(NATIVE))
def test_each_case_has_pis_outcome(name: str, env: ExecutionEnv) -> None:
    """The native case passes on both adapters, as Pi's passes on Node in
    both watch modes; a listing case has no Node outcome (declared)."""
    outcomes = pi_outcomes(name)
    if name in LISTING:
        assert outcomes == []
    else:
        assert outcomes == ["passed", "passed"]
    NATIVE[name](env, OPTIONS)
