"""The headless durable CLI passes images.blockImages as a per-request getter.

``build_profile`` (shared by ``pipy durable start/resume``, ``tui`` and ``rpc``)
reads the workspace's settings as a headless ordinary run does: global, plus
the project's only when the saved or default trust admits it.
"""

import json
import os
from pathlib import Path

import pytest

from pipy_harness import durable_cli
from pipy_harness.native.automation.durable_args import parse_args
from pipy_harness.native.project_trust import ProjectTrustStore


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        location = tmp_path / name
        location.mkdir()
        monkeypatch.setenv(name, str(location))
    (tmp_path / "PIPY_CONFIG_HOME" / "models.json").write_text(
        json.dumps(
            {
                "providers": {
                    "openai": {
                        "api": "openai-completions",
                        "baseUrl": "https://wire.invalid/private-target",
                        "models": [{"id": "gpt-test", "name": "Test"}],
                    }
                }
            }
        )
    )


def _settings(path, blocked):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"images": {"blockImages": blocked}}))


def _getter(workspace):
    command = parse_args(
        [
            "resume",
            "--store",
            str(workspace / "run.sqlite"),
            "--workspace",
            str(workspace),
            "--provider",
            "openai",
            "--model",
            "gpt-test",
        ]
    )
    getter = durable_cli.build_profile(command)._driver.block_images
    assert callable(getter)
    return getter


def _global():
    return Path(os.environ["PIPY_CONFIG_HOME"]) / "settings.json"


@pytest.mark.parametrize("blocked", [False, True])
def test_global_block_images_reaches_the_profile(tmp_path, blocked):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _settings(_global(), blocked)
    assert _getter(workspace)() is blocked


def test_unset_block_images_sends_images(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    assert _getter(workspace)() is False


@pytest.mark.parametrize(
    ("trust", "expected"),
    [(None, True), (False, True), (True, False), ("always", False)],
)
def test_project_block_images_needs_project_trust(tmp_path, trust, expected):
    workspace = tmp_path / "workspace"
    _settings(_global(), True)
    _settings(workspace / ".pipy" / "settings.json", False)
    if trust == "always":
        _global().write_text(
            json.dumps(
                {"images": {"blockImages": True}, "defaultProjectTrust": "always"}
            )
        )
    elif trust is not None:
        ProjectTrustStore().set(workspace, trust)
    # Headless: an undecided project is not asked and stays untrusted.
    assert _getter(workspace)() is expected
