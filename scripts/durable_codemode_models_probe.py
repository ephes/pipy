"""Live capability probe of the code mode model operations (DE38c2).

For each implemented paid operation (``classify`` on the registered System
One row, ``generate_images`` on the cheapest registered image row), calls
it once through the host's typed catalog and transports (the same
``ProviderCatalogState`` code mode scripts read: process environment, auth
store, ``models.json``) when the row's provider has configured auth, and
prints a JSON list of ``{operation, model, status}`` with the result's
``stopReason``, or ``status: "skipped"`` and the reason. Nothing else of a
result (answers, images, error texts) and never a credential value is
printed. Without configured auth it sends nothing. It never logs in.

    uv run python scripts/durable_codemode_models_probe.py
"""

from __future__ import annotations

import json
import os
import threading
from typing import Any

from pipy_harness.native.durable.codemode_model_calls import (
    classify_call,
    generate_images_call,
)
from pipy_harness.native.model_operations import ModelCallOptions

# Operation, model type, provider, id, the smallest valid context.
OPERATIONS: tuple[tuple[str, str, str, str, dict[str, Any]], ...] = (
    (
        "classify",
        "classifier",
        "openrouter",
        "~typesafe/jev-latest",
        {
            "state": {"text": "The sky is blue."},
            "questions": {
                "probe": {
                    "type": "bool",
                    "instructions": "Is the text about the sky?",
                    "criteria": {"true": "it is", "false": "it is not"},
                }
            },
        },
    ),
    (
        "generate_images",
        "image",
        "openrouter",
        "google/gemini-2.5-flash-image",
        {"input": [{"type": "text", "text": "A small blue square."}]},
    ),
)


def host_services() -> tuple[Any, Any]:
    """The host's typed catalog and operations port (DE38c1
    ``model_services``), without a session runtime key."""
    from pipy_harness.native.catalog_state import ProviderCatalogState
    from pipy_harness.native.catalog_types import TypedModelCatalog
    from pipy_harness.native.model_operation_hosts import host_model_operations

    state = ProviderCatalogState(env=dict(os.environ))
    return TypedModelCatalog(state), host_model_operations(state)


def probe(catalog: Any, operations: Any) -> list[dict[str, str]]:
    report: list[dict[str, str]] = []
    for operation, model_type, provider, model_id, context in OPERATIONS:
        model = f"{provider}/{model_id}"
        if catalog.model_of_type(model_type, provider, model_id) is None:
            report.append(
                {
                    "operation": operation,
                    "model": model,
                    "status": "skipped",
                    "reason": "the model is not registered",
                }
            )
            continue
        if not catalog.state.provider_configured(provider):
            report.append(
                {
                    "operation": operation,
                    "model": model,
                    "status": "skipped",
                    "reason": f"provider {provider} has no configured auth",
                }
            )
            continue
        call = classify_call if operation == "classify" else generate_images_call
        result = call(
            {"provider": provider, "id": model_id},
            context,
            catalog=catalog,
            operations=operations,
            options=ModelCallOptions(cancel=threading.Event()),
        )
        report.append(
            {
                "operation": operation,
                "model": model,
                "status": str(result.structured_output.get("stopReason")),
            }
        )
    return report


def main() -> int:
    print(json.dumps(probe(*host_services()), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
