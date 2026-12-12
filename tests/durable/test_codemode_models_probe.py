"""DE38c2: the live capability probe of the two paid model operations.

``scripts/durable_codemode_models_probe.py`` calls each implemented
operation once against the registered OpenRouter row when the host has
configured auth for it, and reports the operation, the model and the
result's status, or why it skipped; never a credential, an answer or an
error text. These tests drive it with an injected catalog state and fake
transports: no live call.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[2] / "scripts/durable_codemode_models_probe.py"
)
spec = importlib.util.spec_from_file_location("codemode_models_probe_tests", SCRIPT)
assert spec and spec.loader
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

SECRET = "PROBE-PLANTED-SECRET"


class State:
    def __init__(self, configured: bool) -> None:
        self.configured = configured
        self.checked: list[str] = []

    def get_all(self) -> list[Any]:
        return []

    def provider_configured(self, provider: str) -> bool:
        self.checked.append(provider)
        return self.configured

    def filter_account_models(self, rows: list[Any]) -> list[Any]:
        return rows


class Transport:
    def __init__(self, stop: str = "stop") -> None:
        self.stop = stop
        self.calls: list[tuple[str, str, Any]] = []

    def classify(self, model: Any, context: Any, options: Any) -> Any:
        self.calls.append(("classify", model.model_id, context))
        return {
            "api": model.api,
            "provider": model.provider_name,
            "model": model.model_id,
            "answers": {"probe": {"value": True}},
            "stopReason": self.stop,
            "errorMessage": f"echo {SECRET}",
            "timestamp": 0,
        }

    def generate_images(self, model: Any, context: Any, options: Any) -> Any:
        self.calls.append(("generate_images", model.model_id, context))
        return {
            "api": model.api,
            "provider": model.provider_name,
            "model": model.model_id,
            "output": [{"type": "text", "text": SECRET}],
            "stopReason": self.stop,
            "timestamp": 0,
        }


def services(state: State, transport: Transport) -> Any:
    from pipy_harness.native.catalog_types import TypedModelCatalog
    from pipy_harness.native.model_operations import ModelOperations

    return (
        TypedModelCatalog(state),
        ModelOperations(
            state.provider_configured,
            classifiers={"openrouter": transport},
            images={"openrouter": transport},
        ),
    )


def test_without_configured_auth_each_operation_is_skipped_with_its_reason():
    state, transport = State(False), Transport()
    report = m.probe(*services(state, transport))
    assert report == [
        {
            "operation": "classify",
            "model": "openrouter/~typesafe/jev-latest",
            "status": "skipped",
            "reason": "provider openrouter has no configured auth",
        },
        {
            "operation": "generate_images",
            "model": "openrouter/google/gemini-2.5-flash-image",
            "status": "skipped",
            "reason": "provider openrouter has no configured auth",
        },
    ]
    assert transport.calls == []


@pytest.mark.parametrize("stop", ["stop", "error"])
def test_with_configured_auth_each_operation_runs_once_and_reports_its_status(stop):
    state, transport = State(True), Transport(stop)
    report = m.probe(*services(state, transport))
    assert [(r["operation"], r["status"]) for r in report] == [
        ("classify", stop),
        ("generate_images", stop),
    ]
    assert [(c[0], c[1]) for c in transport.calls] == [
        ("classify", "~typesafe/jev-latest"),
        ("generate_images", "google/gemini-2.5-flash-image"),
    ]
    # Only the operation, the model and the status: no answer, output,
    # error text or credential.
    assert SECRET not in json.dumps(report)
    assert all(set(r) == {"operation", "model", "status"} for r in report)


def test_main_prints_the_report_as_json(monkeypatch, capsys):
    state, transport = State(False), Transport()
    monkeypatch.setattr(m, "host_services", lambda: services(state, transport))
    assert m.main() == 0
    report = json.loads(capsys.readouterr().out)
    assert [r["status"] for r in report] == ["skipped", "skipped"]
