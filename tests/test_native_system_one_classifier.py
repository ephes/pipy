"""DE38b2: the native classifier transport (TypeSafe System One on
OpenRouter) behind DE38b1's typed classifier port, and the registered
OpenRouter classifier row.

Pi pi-ai (pin ``f9a26365``) ``src/api/typesafe-system-one.ts``,
``src/api/system-one-shared.ts`` (``classifySystemOne``, ``wireRequest``,
``addImages``, ``parseAnswers``), ``src/api/classifier-shared.ts``
(``postClassifierRequest``, ``parseClassifierUsage``),
``src/utils/error-body.ts`` (``formatProviderError``) and
``src/providers/openrouter.ts`` (``classifiers: {"typesafe-system-one"}``).
The cases of ``test/typesafe-system-one.test.ts`` are ported here; the
outgoing requests are captured at an injected HTTP transport, and the
redirect, cancellation and single-dispatch cases also run against local
HTTP servers through the real urllib transport. See
``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38b2).
"""

from __future__ import annotations

import http.server
import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest

from pipy_harness.native.auth_store import AuthStore, ResolvedRequestAuth
from pipy_harness.native.cancellation import CancelToken
from pipy_harness.native.catalog import NativeModelCost, NativeModelCostTier
from pipy_harness.native.catalog_state import ProviderCatalogState
from pipy_harness.native.catalog_types import (
    BUILTIN_CLASSIFIER_MODEL_ROWS,
    NativeClassifierModelSpec,
    TypedModelCatalog,
    public_model_info,
)
from pipy_harness.native.client_identity import HARNESS_IDENTITY
from pipy_harness.native.durable.codemode_model_calls import classify_call
from pipy_harness.native.model_operation_hosts import (
    catalog_request_auth,
    host_model_operations,
)
from pipy_harness.native.model_operation_http import (
    OperationReply,
    OperationTransportError,
    UrllibOperationHTTP,
)
from pipy_harness.native.model_operations import ModelCallOptions, ModelOperations
from pipy_harness.native.providers.system_one import (
    SYSTEM_ONE_API,
    SystemOneClassifier,
)

MARK = "SECRET-MARK-b2"
KEY = f"{MARK}-key"
ROW_ID = "~typesafe/jev-latest"
NOW = 1765400000123

CONTEXT: dict[str, Any] = {
    "state": {"text": "The deployment succeeded, thank you."},
    "questions": {
        "category": {
            "type": "choice",
            "instructions": "Classify the message",
            "criteria": {"success": "Successful", "failure": "Failed"},
        },
        "satisfaction": {
            "type": "score",
            "instructions": "Score satisfaction",
            "criteria": ["low", "neutral", "high"],
        },
        "approved": {
            "type": "bool",
            "instructions": "Does the user approve?",
            "criteria": {"true": "Approval", "false": "No approval"},
        },
    },
}

WIRE_ANSWERS: dict[str, Any] = {
    "category": {
        "type": "choice",
        "choice": "success",
        "probabilities": {"success": 0.9, "failure": 0.1},
        "confidence": 0.8,
    },
    "satisfaction": {"type": "score", "score": 2, "confidence": 0.7},
    "approved": {"type": "noul", "noul": 0.95},
}

ANSWERS: dict[str, Any] = {
    "category": {
        "type": "choice",
        "choice": "success",
        "probabilities": {"success": 0.9, "failure": 0.1},
        "confidence": 0.8,
    },
    "satisfaction": {"type": "score", "score": 2, "confidence": 0.7},
    "approved": {"type": "bool", "probability": 0.95},
}


# -- the injected HTTP transport -----------------------------------------------------


@dataclass
class Sent:
    url: str
    headers: dict[str, str]
    body: bytes
    timeout_seconds: float | None

    @property
    def json(self) -> Any:
        return json.loads(self.body)

    def header(self, name: str) -> str | None:
        found = [v for k, v in self.headers.items() if k.lower() == name.lower()]
        assert len(found) <= 1, self.headers
        return found[0] if found else None


Reply = OperationReply | BaseException | Callable[[CancelToken], OperationReply]


@dataclass
class FakeHTTP:
    """Records every outgoing request and answers from a script."""

    replies: list[Reply] = field(default_factory=list)
    sent: list[Sent] = field(default_factory=list)

    def post(
        self,
        url: str,
        *,
        headers: Any,
        body: bytes,
        timeout_seconds: float | None,
        cancel_token: CancelToken,
    ) -> OperationReply:
        self.sent.append(Sent(url, dict(headers), body, timeout_seconds))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, BaseException):
            raise reply
        if callable(reply):
            return reply(cancel_token)
        return reply


def ok(body: Any, status: int = 200) -> OperationReply:
    payload = body if isinstance(body, bytes) else json.dumps(body).encode()
    return OperationReply(status=status, body=payload)


# -- host state ----------------------------------------------------------------------


def host_state(
    root: Path,
    *,
    key: str | None = KEY,
    providers: dict[str, Any] | None = None,
) -> ProviderCatalogState:
    (root / "models.json").write_text(json.dumps({"providers": providers or {}}))
    if key is not None:
        (root / "auth.json").write_text(
            json.dumps({"openrouter": {"type": "api_key", "key": key}})
        )
    return ProviderCatalogState(
        models_json_path=root / "models.json",
        auth_store=AuthStore(path=root / "auth.json"),
        env={},
    )


@dataclass
class Host:
    state: ProviderCatalogState
    catalog: TypedModelCatalog
    operations: ModelOperations
    http: FakeHTTP


def host(root: Path, *replies: Reply, identity: Any = None, **state: Any) -> Host:
    value = host_state(root, **state)
    fake = FakeHTTP(list(replies) or [ok({"answers": WIRE_ANSWERS})])
    operations = host_model_operations(
        value, http=fake, identity=identity, clock=lambda: NOW
    )
    return Host(value, TypedModelCatalog(value), operations, fake)


def classify(h: Host, context: Any = None, *, model: Any = None, cancel: Any = None):
    return classify_call(
        model or {"provider": "openrouter", "id": ROW_ID},
        CONTEXT if context is None else context,
        catalog=h.catalog,
        operations=h.operations,
        options=ModelCallOptions(cancel=cancel),
    )


def row(**overrides: Any) -> NativeClassifierModelSpec:
    base = NativeClassifierModelSpec(
        provider_name="typesafe",
        model_id="jev-latest",
        display_name="Jev",
        api=SYSTEM_ONE_API,
        context_window=64000,
        base_url="https://api.typesafe.ai/v1/",
    )
    return replace(base, **overrides)


def direct(
    model: NativeClassifierModelSpec,
    context: dict[str, Any],
    *replies: Reply,
    cancel: threading.Event | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[dict[str, Any], FakeHTTP]:
    """The transport alone, as the port calls it (Pi ``classify``)."""

    fake = FakeHTTP(list(replies) or [ok({"answers": WIRE_ANSWERS})])
    transport = SystemOneClassifier(
        auth=lambda _row: ResolvedRequestAuth(
            ok=True, api_key="secret", headers=dict(headers or {})
        ),
        http=fake,
        clock=lambda: NOW,
    )
    result = transport.classify(model, context, ModelCallOptions(cancel=cancel))
    return result, fake


def image(data: str = "cG5n", mime: str = "image/png") -> dict[str, str]:
    return {"type": "image", "data": data, "mimeType": mime}


# -- the registered row --------------------------------------------------------------


def test_the_registered_openrouter_system_one_row(tmp_path):
    """Pi's OpenRouter catalog: decision models are classifier rows on
    the TypeSafe System One API, served at OpenRouter's base URL, with
    OpenRouter's image form (``state-image-urls``, no opt-in header)."""
    assert [r.reference for r in BUILTIN_CLASSIFIER_MODEL_ROWS] == [
        f"openrouter/{ROW_ID}"
    ]
    (registered,) = BUILTIN_CLASSIFIER_MODEL_ROWS
    assert registered.api == SYSTEM_ONE_API == "typesafe-system-one"
    assert registered.base_url == "https://openrouter.ai/api/v1"
    assert registered.input == ("text", "image")
    assert registered.compat == {
        "imageInput": "state-image-urls",
        "sendImageOptInHeader": False,
    }
    assert public_model_info(registered) == {
        "id": ROW_ID,
        "name": "TypeSafe: Jev Latest",
        "api": "typesafe-system-one",
        "provider": "openrouter",
        "type": "classifier",
        "input": ["text", "image"],
        "cost": {"input": 0.042, "output": 0.0, "cacheRead": 0.0, "cacheWrite": 0.0},
        "contextWindow": 262144,
    }
    with_key = TypedModelCatalog(host_state(tmp_path))
    assert with_key.available_of_type("classifier") == [registered]
    assert with_key.model_of_type("classifier", "openrouter", ROW_ID) == registered
    assert with_key.models_of_type("image") == []  # b3
    without = tmp_path / "nokey"
    without.mkdir()
    assert (
        TypedModelCatalog(host_state(without, key=None)).available_of_type("classifier")
        == []
    )


# -- wire shapes ---------------------------------------------------------------------


def test_choice_score_and_bool_go_out_as_system_one_with_bool_as_noul(tmp_path):
    """Pi "maps public bool questions and answers to TypeSafe noul values"
    and "posts OpenRouter System One requests to its TypeSafe-compatible
    endpoint", through the port with the registered row."""
    h = host(
        tmp_path,
        ok(
            {
                "id": "gen-dec-1",
                "provider": "TypeSafe",
                "answers": WIRE_ANSWERS,
                "usage": {
                    "input_tokens": 308,
                    "output_tokens": 23,
                    "cost": 0.000012936,
                },
            }
        ),
    )
    called = classify(h)
    (sent,) = h.http.sent
    assert sent.url == "https://openrouter.ai/api/v1/systemone"
    # Pi sets no timeout; native bounds each socket operation so a stalled
    # connect cannot hold the call (review round 1).
    assert sent.timeout_seconds == 300.0
    assert sent.header("Authorization") == f"Bearer {KEY}"
    assert sent.header("Content-Type") == "application/json"
    assert sent.header("TypeSafe-Danger-Zone-Images") is None
    questions = dict(CONTEXT["questions"])
    questions["approved"] = {**questions["approved"], "type": "noul"}
    assert sent.json == {
        "model": ROW_ID,
        "state": CONTEXT["state"],
        "questions": questions,
    }
    # The bytes are JSON.stringify's: compact, key order kept, the noul
    # type in the bool question's own position.
    assert (
        sent.body
        == json.dumps(
            {"model": ROW_ID, "state": CONTEXT["state"], "questions": questions},
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
    )
    assert list(sent.json["questions"]["approved"]) == [
        "type",
        "instructions",
        "criteria",
    ]
    result = called.structured_output
    assert result["answers"] == ANSWERS
    assert list(result) == [
        "api",
        "provider",
        "model",
        "answers",
        "stopReason",
        "timestamp",
        "usage",
    ]
    assert result["api"] == "typesafe-system-one"
    assert result["provider"] == "openrouter"
    assert result["model"] == ROW_ID
    assert result["stopReason"] == "stop"
    assert result["timestamp"] == NOW
    # Priced from the catalog like chat usage; matches OpenRouter's
    # reported cost (Pi ignores the reported one here).
    usage = result["usage"]
    assert {k: usage[k] for k in ("input", "output", "cacheRead", "cacheWrite")} == {
        "input": 308,
        "output": 23,
        "cacheRead": 0,
        "cacheWrite": 0,
    }
    assert usage["totalTokens"] == 331
    assert usage["cost"]["total"] == pytest.approx(0.000012936, abs=1e-12)
    assert "totalFromProvider" not in usage["cost"]
    assert called.usage is not None and called.usage.total_tokens == 331
    assert called.is_error is False
    assert called.output_text == f"classify openrouter/{ROW_ID} done"


def test_without_usage_the_result_has_none(tmp_path):
    h = host(tmp_path)
    result = classify(h).structured_output
    assert "usage" not in result
    assert result["answers"] == ANSWERS


def test_images_go_to_openrouter_as_image_url_parts_before_the_state(tmp_path):
    """Pi "sends images to OpenRouter as image_url parts in the state"."""
    h = host(tmp_path)
    called = classify(h, {**CONTEXT, "images": [image(), image("anBn", "image/jpeg")]})
    assert called.structured_output["stopReason"] == "stop"
    (sent,) = h.http.sent
    assert sent.json == {
        "model": ROW_ID,
        "state": [
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,cG5n"}},
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,anBn"}},
            CONTEXT["state"],
        ],
        "questions": sent.json["questions"],
    }
    assert sent.header("TypeSafe-Danger-Zone-Images") is None


def test_an_image_only_list_and_an_empty_image_list(tmp_path):
    """No images or an empty list keep the plain state."""
    h = host(tmp_path)
    classify(h, {**CONTEXT, "images": []})
    assert h.http.sent[0].json["state"] == CONTEXT["state"]
    assert "assets" not in h.http.sent[0].json


def test_typesafe_assets_with_the_opt_in_header():
    """Pi "sends images to TypeSafe as assets with the opt-in header"."""
    model = row(input=("text", "image"))
    result, fake = direct(
        model, {**CONTEXT, "images": [image(), image("anBlZw==", "image/jpeg")]}
    )
    assert result["stopReason"] == "stop"
    (sent,) = fake.sent
    assert sent.url == "https://api.typesafe.ai/v1/systemone"
    assert sent.json["state"] == ["<image-1>", "<image-2>", CONTEXT["state"]]
    assert sent.json["assets"] == {
        "<image-1>": {"type": "image", "format": "png", "data_base64": "cG5n"},
        "<image-2>": {"type": "image", "format": "jpeg", "data_base64": "anBlZw=="},
    }
    assert sent.header("TypeSafe-Danger-Zone-Images") == "true"
    plain, fake = direct(model, CONTEXT)
    assert plain["stopReason"] == "stop"
    assert fake.sent[0].json["state"] == CONTEXT["state"]
    assert "assets" not in fake.sent[0].json
    assert fake.sent[0].header("TypeSafe-Danger-Zone-Images") is None


def test_image_formats_typesafe_does_not_accept_are_refused_before_sending():
    result, fake = direct(
        row(input=("text", "image")),
        {**CONTEXT, "images": [image("d2VicA==", "image/webp")]},
    )
    assert fake.sent == []
    assert result["stopReason"] == "error"
    assert result["errorMessage"] == (
        "System One API accepts PNG and JPEG images for jev-latest, got image/webp"
    )


def test_image_input_for_a_text_only_row_is_refused_before_sending():
    result, fake = direct(row(), {**CONTEXT, "images": [image()]})
    assert fake.sent == []
    assert result["errorMessage"] == (
        "System One API does not support image input for jev-latest"
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"provider_name": "openrouter", "base_url": "https://proxy.example.com/v1"},
        {"provider_name": "custom", "base_url": "https://us.openrouter.ai/api/v1"},
        {
            "provider_name": "custom",
            "base_url": "https://proxy.example.com/v1",
            "compat": {"imageInput": "state-image-urls", "sendImageOptInHeader": False},
        },
    ],
)
def test_openrouters_image_form_by_provider_host_or_compat(overrides):
    """Pi "sends OpenRouter's image form to %s"."""
    model = row(model_id="typesafe/jev-1.14", input=("text", "image"), **overrides)
    result, fake = direct(model, {**CONTEXT, "images": [image()]})
    assert result["stopReason"] == "stop"
    assert fake.sent[0].json["state"] == [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,cG5n"}},
        CONTEXT["state"],
    ]
    assert "assets" not in fake.sent[0].json
    assert fake.sent[0].header("TypeSafe-Danger-Zone-Images") is None


def test_compat_overrides_the_detected_image_settings_per_field():
    model = row(input=("text", "image"), compat={"sendImageOptInHeader": False})
    _, fake = direct(model, {**CONTEXT, "images": [image()]})
    assert "assets" in fake.sent[0].json
    assert fake.sent[0].header("TypeSafe-Danger-Zone-Images") is None


def test_clefs_images_list_form():
    """``compat.imageInput: images``: data URLs, PNG/JPEG/WebP, at most four."""
    model = row(input=("text", "image"), compat={"imageInput": "images"})
    result, fake = direct(
        model, {**CONTEXT, "images": [image(), image("d2VicA==", "image/webp")]}
    )
    assert result["stopReason"] == "stop"
    assert fake.sent[0].json["images"] == [
        "data:image/png;base64,cG5n",
        "data:image/webp;base64,d2VicA==",
    ]
    assert fake.sent[0].json["state"] == CONTEXT["state"]
    many, fake = direct(model, {**CONTEXT, "images": [image()] * 5})
    assert fake.sent == []
    assert many["errorMessage"] == (
        "System One API accepts at most 4 images for jev-latest, got 5"
    )
    gif, fake = direct(model, {**CONTEXT, "images": [image("R0lG", "image/gif")]})
    assert fake.sent == []
    assert gif["errorMessage"] == (
        "System One API accepts PNG, JPEG, and WebP images for jev-latest, got image/gif"
    )


def test_a_row_of_another_classifier_api_is_refused_before_sending():
    """Pi "rejects models for other classifier APIs"."""
    result, fake = direct(row(api="cloudflare-workers-ai-system-one"), CONTEXT)
    assert fake.sent == []
    assert result["stopReason"] == "error"
    assert result["errorMessage"] == (
        "Unsupported classifier API: cloudflare-workers-ai-system-one"
    )
    assert result["answers"] == {}


def test_prototype_sensitive_question_ids_are_kept():
    context = {
        "state": {},
        "questions": {
            "__proto__": {
                "type": "bool",
                "instructions": "Is this true?",
                "criteria": {"true": "Yes", "false": "No"},
            }
        },
    }
    result, _ = direct(
        row(), context, ok({"answers": {"__proto__": {"type": "noul", "noul": 0.75}}})
    )
    assert result["stopReason"] == "stop"
    assert result["answers"] == {"__proto__": {"type": "bool", "probability": 0.75}}


def test_model_and_configured_headers_merge_case_insensitively(tmp_path):
    """Pi "merges headers case-insensitively": configured headers override
    the defaults, one spelling of each name goes out; the client identity
    sits below everything (OpenRouter attribution)."""
    h = host(
        tmp_path,
        identity=HARNESS_IDENTITY,
        providers={"openrouter": {"headers": {"x-source": f"{MARK}-provider-header"}}},
    )
    classify(h)
    (sent,) = h.http.sent
    assert sent.header("X-Source") == f"{MARK}-provider-header"
    assert sent.header("HTTP-Referer") == "https://pi.dev"
    assert sent.header("X-OpenRouter-Title") == "pi"
    assert (sent.header("User-Agent") or "").startswith("pipy")
    names = [name.lower() for name in sent.headers]
    assert len(names) == len(set(names))
    _, fake = direct(row(), CONTEXT, headers={"authorization": "Bearer request"})
    assert fake.sent[0].header("Authorization") == "Bearer request"


def test_an_auth_header_config_sends_the_resolved_key(tmp_path):
    h = host(
        tmp_path,
        key=None,
        providers={
            "openrouter": {
                "apiKey": f"{MARK}-config-key",
                "authHeader": True,
                "headers": {"X-Config": "on"},
            }
        },
    )
    called = classify(h)
    assert called.structured_output["stopReason"] == "stop"
    assert h.http.sent[0].header("Authorization") == f"Bearer {MARK}-config-key"
    assert h.http.sent[0].header("X-Config") == "on"
    assert h.state.error is None


# -- parsed answers, usage and provider errors ----------------------------------------


def test_malformed_answers_are_an_error_that_keeps_the_billed_usage(tmp_path):
    """Pi "returns malformed responses as classifier errors"."""
    h = host(
        tmp_path, ok({"answers": {}, "usage": {"input_tokens": 10, "output_tokens": 2}})
    )
    called = classify(h)
    result = called.structured_output
    assert result["stopReason"] == "error"
    assert result["answers"] == {}
    assert (
        result["errorMessage"] == "System One API did not return an answer for category"
    )
    assert result["usage"]["input"] == 10 and result["usage"]["output"] == 2
    assert called.is_error and called.usage is not None


@pytest.mark.parametrize(
    ("answers", "message"),
    [
        ([], "System One API returned an unexpected response"),
        (
            {
                **WIRE_ANSWERS,
                "category": {"type": "score", "score": 1, "confidence": 1},
            },
            "System One API did not return a choice answer for category",
        ),
        (
            {**WIRE_ANSWERS, "satisfaction": {"type": "choice"}},
            "System One API did not return a score answer for satisfaction",
        ),
        (
            {**WIRE_ANSWERS, "approved": {"type": "bool", "probability": 1}},
            "System One API did not return a bool answer for approved",
        ),
        (
            {**WIRE_ANSWERS, "approved": {"type": "noul", "noul": "high"}},
            "System One API returned an invalid probability for approved",
        ),
        (
            {**WIRE_ANSWERS, "approved": {"type": "noul", "noul": True}},
            "System One API returned an invalid probability for approved",
        ),
        (
            {**WIRE_ANSWERS, "approved": {"type": "noul", "noul": 10**400}},
            "System One API returned an invalid probability for approved",
        ),
        (
            {
                **WIRE_ANSWERS,
                "category": {**WIRE_ANSWERS["category"], "probabilities": {"a": None}},
            },
            "System One API returned an invalid probability for category.a",
        ),
        (
            {
                **WIRE_ANSWERS,
                "category": {**WIRE_ANSWERS["category"], "probabilities": []},
            },
            "System One API returned invalid probabilities for category",
        ),
        (
            {**WIRE_ANSWERS, "satisfaction": {"type": "score", "score": 2}},
            "System One API returned an invalid confidence for satisfaction",
        ),
    ],
)
def test_answer_shapes_pi_rejects(answers, message):
    result, _ = direct(row(), CONTEXT, ok({"answers": answers}))
    assert result["stopReason"] == "error"
    assert result["errorMessage"] == message
    assert result["answers"] == {}


def test_malformed_usage_is_ignored():
    """Pi "ignores malformed usage"."""
    result, _ = direct(
        row(),
        CONTEXT,
        ok(
            {
                "answers": WIRE_ANSWERS,
                "usage": {"input_tokens": "many", "output_tokens": 3},
            }
        ),
    )
    assert result["stopReason"] == "stop"
    assert result["usage"]["input"] == 0
    assert result["usage"]["output"] == 3
    assert result["usage"]["totalTokens"] == 3
    for usage in ({"cost": 0.1}, [], "x", None):
        result, _ = direct(
            row(), CONTEXT, ok({"answers": WIRE_ANSWERS, "usage": usage})
        )
        assert result["stopReason"] == "stop"
        assert "usage" not in result


def test_tiered_prices_apply_to_the_usage():
    model = row(
        cost=NativeModelCost(
            input=1.0,
            output=2.0,
            tiers=(
                NativeModelCostTier(input_tokens_above=500_000, input=0.5, output=1.0),
            ),
        ),
    )
    result, _ = direct(
        model,
        CONTEXT,
        ok(
            {
                "answers": WIRE_ANSWERS,
                "usage": {"input_tokens": 1_000_000, "output_tokens": 500_000},
            }
        ),
    )
    # The tier above 500k input tokens prices the whole request.
    assert result["usage"]["cost"] == {
        "input": 0.5,
        "output": 0.5,
        "cacheRead": 0.0,
        "cacheWrite": 0.0,
        "total": 1.0,
    }
    below, _ = direct(
        model,
        CONTEXT,
        ok(
            {
                "answers": WIRE_ANSWERS,
                "usage": {"input_tokens": 500_000, "output_tokens": 0},
            }
        ),
    )
    assert below["usage"]["cost"]["input"] == 0.5
    assert below["usage"]["cost"]["total"] == 0.5


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (
            ok({"error": {"message": "bad questions"}}, 400),
            'System One API error (400): {"error": {"message": "bad questions"}}',
        ),
        (ok(b"", 500), "System One API error (500): System One API returned 500"),
        (ok(b"  overloaded \n", 503), "System One API error (503): overloaded"),
        (
            ok(b"x" * 4010, 502),
            "System One API error (502): " + "x" * 4000 + "... [truncated 10 chars]",
        ),
        (ok(b"not json"), "System One API returned invalid JSON"),
        (ok([1, 2]), "System One API returned an unexpected response"),
        (ok(b"\xff\xfe"), "System One API returned invalid JSON"),
        (
            ConnectionResetError("connection reset by peer"),
            "System One API request failed: connection reset by peer",
        ),
    ],
)
def test_provider_errors_are_error_results_after_exactly_one_request(
    tmp_path, reply, message
):
    h = host(tmp_path, reply)
    called = classify(h)
    result = called.structured_output
    assert len(h.http.sent) == 1
    assert result["stopReason"] == "error"
    assert result["errorMessage"] == message
    assert result["answers"] == {}
    assert "usage" not in result
    assert called.is_error


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_reply_is_a_provider_error(tmp_path, status):
    h = host(tmp_path, ok(b"", status))
    result = classify(h).structured_output
    assert len(h.http.sent) == 1
    assert result["stopReason"] == "error"
    assert (
        result["errorMessage"] == f"System One API error ({status}): redirect refused"
    )


# -- credentials ---------------------------------------------------------------------


def test_absent_auth_sends_nothing(tmp_path):
    h = host(tmp_path, key=None)
    called = classify(h)
    assert h.http.sent == []
    assert called.structured_output["stopReason"] == "error"
    assert called.structured_output["errorMessage"] == (
        "Provider is not configured: openrouter"
    )


def test_a_configured_provider_whose_key_does_not_resolve_sends_nothing():
    fake = FakeHTTP([ok({"answers": WIRE_ANSWERS})])
    for auth in (
        ResolvedRequestAuth(ok=True, api_key=None),
        ResolvedRequestAuth(ok=True, api_key=""),
    ):
        transport = SystemOneClassifier(
            auth=lambda _row, a=auth: a, http=fake, clock=lambda: NOW
        )
        result = transport.classify(row(), CONTEXT, ModelCallOptions())
        assert result["errorMessage"] == "No API key for provider: typesafe"
    refused = SystemOneClassifier(
        auth=lambda _row: ResolvedRequestAuth(
            ok=False, error='No API key found for "typesafe"'
        ),
        http=fake,
        clock=lambda: NOW,
    )
    result = refused.classify(row(), CONTEXT, ModelCallOptions())
    assert result["errorMessage"] == 'No API key found for "typesafe"'
    assert fake.sent == []


def test_the_key_comes_from_the_host_auth_store_at_each_call(tmp_path):
    h = host(tmp_path)
    classify(h)
    (tmp_path / "auth.json").write_text(
        json.dumps({"openrouter": {"type": "api_key", "key": f"{MARK}-rotated"}})
    )
    h.state.refresh()
    classify(h)
    assert [s.header("Authorization") for s in h.http.sent] == [
        f"Bearer {KEY}",
        f"Bearer {MARK}-rotated",
    ]
    auth = catalog_request_auth(h.state)(BUILTIN_CLASSIFIER_MODEL_ROWS[0])
    assert auth.ok and auth.api_key == f"{MARK}-rotated"


def test_no_credential_reaches_any_outcome(tmp_path):
    """The provider may echo the request: its error body carries the key
    and a configured header; neither reaches the result, its text or the
    usage, for any kind of outcome."""
    providers = {"openrouter": {"headers": {"X-Tenant": f"{MARK}-tenant-header"}}}
    echo = json.dumps(
        {"error": f"bad key Bearer {KEY} for tenant {MARK}-tenant-header"}
    ).encode()
    outcomes = [
        ok({"answers": WIRE_ANSWERS, "usage": {"input_tokens": 1, "output_tokens": 1}}),
        OperationReply(401, echo),
        OperationReply(302, echo),
        OperationReply(200, echo),
        ConnectionResetError(f"reset while sending {KEY}"),
        ok({"answers": {"category": f"{KEY}"}}),
    ]
    seen = []
    for index, reply in enumerate(outcomes):
        root = tmp_path / str(index)
        root.mkdir()
        h = host(root, reply, providers=providers)
        called = classify(h)
        assert h.http.sent[0].header("X-Tenant") == f"{MARK}-tenant-header"
        text = json.dumps(called.structured_output) + called.output_text
        assert MARK not in text, text
        seen.append(called.structured_output["stopReason"])
    assert seen == ["stop", "error", "error", "error", "error", "error"]
    no_key = tmp_path / "absent"
    no_key.mkdir()
    called = classify(host(no_key, key=None, providers=providers))
    assert MARK not in json.dumps(called.structured_output)


# -- providers without the operation -------------------------------------------------


def test_a_chat_only_provider_stays_unsupported(tmp_path):
    """Only OpenRouter registers the classifier; a classifier row of a
    chat-only provider (anthropic) gets the port's error, no request."""
    h = host(tmp_path)
    (tmp_path / "auth.json").write_text(
        json.dumps(
            {
                "openrouter": {"type": "api_key", "key": KEY},
                "anthropic": {"type": "api_key", "key": f"{MARK}-anthropic"},
            }
        )
    )
    h.state.refresh()
    stray = row(provider_name="anthropic", model_id="judge")
    catalog = TypedModelCatalog(
        h.state, classifier_rows=(*BUILTIN_CLASSIFIER_MODEL_ROWS, stray)
    )
    called = classify_call(
        {"provider": "anthropic", "id": "judge"},
        CONTEXT,
        catalog=catalog,
        operations=h.operations,
        options=ModelCallOptions(),
    )
    assert h.http.sent == []
    assert called.structured_output["errorMessage"] == (
        "Provider anthropic does not support classification"
    )
    assert sorted(h.operations.classifiers) == ["openrouter"]
    assert dict(h.operations.images) == {}  # b3


# -- cancellation --------------------------------------------------------------------


def test_a_cancel_during_the_request_aborts_it(tmp_path):
    cancel = threading.Event()
    entered = threading.Event()

    def blocked(token: CancelToken) -> OperationReply:
        entered.set()
        assert token.event.wait(10), "the cancel never reached the transport"
        token.raise_if_cancelled()
        raise AssertionError("unreachable")

    h = host(tmp_path, blocked)
    threading.Timer(0.01, lambda: entered.wait(10) and cancel.set()).start()
    called = classify(h, cancel=cancel)
    result = called.structured_output
    assert len(h.http.sent) == 1
    assert result["stopReason"] == "aborted"
    assert result["errorMessage"] == "This operation was aborted"
    assert called.is_error


def test_a_cancel_after_the_reply_still_aborts(tmp_path):
    """Pi: ``signal.aborted`` decides the stop reason of a failure; a
    cancel that lands while the reply is parsed aborts it."""
    cancel = threading.Event()

    def answered(token: CancelToken) -> OperationReply:
        cancel.set()
        assert token.event.wait(10)
        return ok({"answers": {}})

    result = classify(host(tmp_path, answered), cancel=cancel).structured_output
    assert result["stopReason"] == "aborted"


# -- the real urllib transport against local servers ----------------------------------


@dataclass
class Seen:
    path: str
    headers: dict[str, str]


@contextmanager
def server(
    respond: Callable[[http.server.BaseHTTPRequestHandler, list[Seen]], None],
) -> Iterator[tuple[str, list[Seen]]]:
    seen: list[Seen] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - http.server's name
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            seen.append(Seen(self.path, {k: v for k, v in self.headers.items()}))
            respond(self, seen)

        def do_GET(self) -> None:  # noqa: N802
            seen.append(Seen(self.path, {k: v for k, v in self.headers.items()}))
            respond(self, seen)

        def log_message(self, *args: Any) -> None:
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}", seen
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(10)


def send(
    handler: http.server.BaseHTTPRequestHandler,
    status: int,
    body: bytes,
    **headers: str,
) -> None:
    handler.send_response(status)
    for name, value in headers.items():
        handler.send_header(name.replace("_", "-"), value)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def real(base_url: str) -> SystemOneClassifier:
    return SystemOneClassifier(
        auth=lambda _row: ResolvedRequestAuth(
            ok=True, api_key=KEY, headers={"X-Tenant": f"{MARK}-tenant"}
        ),
        http=UrllibOperationHTTP(),
        clock=lambda: NOW,
        timeout_seconds=10.0,
    )


def served_row(base_url: str) -> NativeClassifierModelSpec:
    return row(
        provider_name="openrouter", model_id=ROW_ID, base_url=f"{base_url}/api/v1"
    )


def test_the_real_transport_posts_once_and_parses_the_answer():
    with server(
        lambda h, _seen: send(h, 200, json.dumps({"answers": WIRE_ANSWERS}).encode())
    ) as (base, seen):
        result = real(base).classify(served_row(base), CONTEXT, ModelCallOptions())
    assert result["stopReason"] == "stop", result
    assert result["answers"] == ANSWERS
    assert [s.path for s in seen] == ["/api/v1/systemone"]
    assert seen[0].headers["Authorization"] == f"Bearer {KEY}"


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_cross_origin_redirect_is_refused_and_its_target_gets_no_request(status):
    with server(
        lambda h, _seen: send(h, 200, json.dumps({"answers": WIRE_ANSWERS}).encode())
    ) as (
        target,
        target_seen,
    ):
        with server(
            lambda h, _seen: send(h, status, b"", Location=f"{target}/api/v1/systemone")
        ) as (origin, origin_seen):
            result = real(origin).classify(
                served_row(origin), CONTEXT, ModelCallOptions()
            )
    assert result["stopReason"] == "error"
    assert (
        result["errorMessage"] == f"System One API error ({status}): redirect refused"
    )
    assert len(origin_seen) == 1
    assert target_seen == []
    assert MARK not in json.dumps(result)


@pytest.mark.parametrize(
    ("status", "headers"),
    [(500, {"Retry_After": "0"}), (429, {"Retry_After": "0"}), (503, {}), (502, {})],
)
def test_a_retryable_status_is_never_sent_again(status, headers):
    """No generic retry path repeats a paid call: one request, an error
    result (Pi retries inside ``postClassifierRequest``; native does not,
    a declared difference)."""
    with server(lambda h, _seen: send(h, status, b"busy", **headers)) as (base, seen):
        result = real(base).classify(served_row(base), CONTEXT, ModelCallOptions())
        time.sleep(0.05)
    assert len(seen) == 1
    assert result["errorMessage"] == f"System One API error ({status}): busy"


def test_a_dropped_connection_is_never_sent_again():
    def drop(handler: http.server.BaseHTTPRequestHandler, _seen: list[Seen]) -> None:
        handler.close_connection = True
        handler.connection.shutdown(2)

    with server(drop) as (base, seen):
        result = real(base).classify(served_row(base), CONTEXT, ModelCallOptions())
        time.sleep(0.05)
    assert len(seen) == 1
    assert result["stopReason"] == "error"
    assert result["errorMessage"].startswith("System One API request failed: ")


def test_a_cancel_closes_the_real_request_while_the_server_holds_it():
    release = threading.Event()
    arrived = threading.Event()

    def hold(handler: http.server.BaseHTTPRequestHandler, _seen: list[Seen]) -> None:
        arrived.set()
        release.wait(10)
        try:
            send(handler, 200, json.dumps({"answers": WIRE_ANSWERS}).encode())
        except OSError:
            pass

    cancel = threading.Event()
    with server(hold) as (base, seen):
        threading.Thread(
            target=lambda: arrived.wait(10) and cancel.set(), daemon=True
        ).start()
        started = time.monotonic()
        result = real(base).classify(
            served_row(base), CONTEXT, ModelCallOptions(cancel=cancel)
        )
        elapsed = time.monotonic() - started
        release.set()
    assert result["stopReason"] == "aborted"
    assert result["errorMessage"] == "This operation was aborted"
    assert len(seen) == 1
    assert elapsed < 5


def test_a_call_already_cancelled_sends_nothing_through_the_port(tmp_path):
    cancel = threading.Event()
    cancel.set()
    h = host(tmp_path)
    result = classify(h, cancel=cancel).structured_output
    assert h.http.sent == []
    assert result["stopReason"] == "aborted"


# -- review round 1 ------------------------------------------------------------------


def test_a_successful_answer_that_echoes_a_credential_is_an_error(tmp_path):
    """Review rounds 1 and 2: a provider could put the key or a configured
    header value into an answer's text or keys; the reply is refused whole
    (nothing is rewritten), its billed usage kept."""
    providers = {"openrouter": {"headers": {"X-Tenant": f"{MARK}-tenant"}}}
    echoes = [
        {"choice": f"success {KEY}"},
        {"probabilities": {f"{MARK}-tenant": 0.9, "failure": 0.1}},
    ]
    for index, change in enumerate(echoes):
        root = tmp_path / str(index)
        root.mkdir()
        answers = {
            **WIRE_ANSWERS,
            "category": {**WIRE_ANSWERS["category"], **change},
        }
        reply = ok(
            {"answers": answers, "usage": {"input_tokens": 3, "output_tokens": 1}}
        )
        result = classify(host(root, reply, providers=providers)).structured_output
        assert result["stopReason"] == "error"
        assert result["errorMessage"] == (
            "System One API returned a reply that echoes a request credential"
        )
        assert result["answers"] == {}
        assert result["usage"]["input"] == 3
        assert MARK not in json.dumps(result)


def test_an_echoed_credential_withholds_the_error_body_in_any_spelling(tmp_path):
    """Review rounds 1 and 2: the key at the 4000-character cut, a header
    value echoed JSON-escaped (quote, backslash, non-ASCII) or with ``\\/``
    escapes, and a short API key inside a longer word: the body is withheld
    whole, so no prefix or escaped copy survives."""
    tricky = f'{MARK}"q\\b/ü'
    providers = {"openrouter": {"headers": {"X-Tenant": tricky}}}
    bodies = [
        ("y" * 3995 + KEY).encode(),
        json.dumps({"error": f"tenant {tricky}"}).encode(),
        json.dumps({"error": f"tenant {tricky}"}, ensure_ascii=False).encode(),
        json.dumps({"error": f"tenant {tricky}"}).replace("/", "\\/").encode(),
    ]
    for index, body in enumerate(bodies):
        root = tmp_path / str(index)
        root.mkdir()
        h = host(root, OperationReply(400, body), providers=providers)
        message = classify(h).structured_output["errorMessage"]
        assert message == (
            "System One API error (400): response body withheld, it echoes a "
            "request credential"
        ), (index, message)
    short = tmp_path / "short"
    short.mkdir()
    h = host(short, OperationReply(500, b"bad token xk7y"), key="k7")
    assert "k7" not in classify(h).structured_output["errorMessage"]
    # A short header value is no credential: ordinary text stays readable.
    plain = tmp_path / "plain"
    plain.mkdir()
    h = host(
        plain,
        OperationReply(503, b"service is on fire"),
        providers={"openrouter": {"headers": {"X-Flag": "on"}}},
    )
    assert classify(h).structured_output["errorMessage"] == (
        "System One API error (503): service is on fire"
    )


def test_a_configured_base_url_moves_the_endpoint_with_its_credentials(tmp_path):
    """Review round 1: a ``models.json`` OpenRouter entry that points at a
    gateway moves the classifier row's endpoint too, so the gateway's key
    and headers never go to openrouter.ai."""
    providers = {
        "openrouter": {
            "baseUrl": "https://gateway.example/or/v1/",
            "apiKey": f"{MARK}-gateway-key",
            "headers": {"X-Gateway": f"{MARK}-gateway-header"},
        }
    }
    h = host(tmp_path, key=None, providers=providers)
    assert h.state.error is None
    called = classify(h)
    assert called.structured_output["stopReason"] == "stop"
    (sent,) = h.http.sent
    assert sent.url == "https://gateway.example/or/v1/systemone"
    assert sent.header("Authorization") == f"Bearer {MARK}-gateway-key"
    # The public row keeps no URL either way.
    assert "baseUrl" not in public_model_info(BUILTIN_CLASSIFIER_MODEL_ROWS[0])


def test_bare_nan_or_infinity_is_not_json(tmp_path):
    """Review round 1: ``JSON.parse`` refuses them, so the whole reply is
    invalid even when the answers are fine."""
    for constant in (b"NaN", b"Infinity", b"-Infinity"):
        root = tmp_path / constant.decode()
        root.mkdir()
        body = (
            b'{"answers": '
            + json.dumps(WIRE_ANSWERS).encode()
            + b', "x": '
            + constant
            + b"}"
        )
        result = classify(host(root, ok(body))).structured_output
        assert result["stopReason"] == "error"
        assert result["errorMessage"] == "System One API returned invalid JSON"


def test_a_redirect_whose_body_never_comes_is_refused_at_once():
    """Review round 1: the refused redirect's body is not read, so a server
    that sends the 3xx headers and holds the body cannot hold the call."""
    release = threading.Event()

    def hold(handler: http.server.BaseHTTPRequestHandler, _seen: list[Seen]) -> None:
        handler.send_response(302)
        handler.send_header("Location", "http://127.0.0.1:9/elsewhere")
        handler.send_header("Content-Length", "100")
        handler.end_headers()
        handler.wfile.flush()
        release.wait(10)

    with server(hold) as (base, seen):
        started = time.monotonic()
        result = real(base).classify(served_row(base), CONTEXT, ModelCallOptions())
        elapsed = time.monotonic() - started
        release.set()
    assert result["errorMessage"] == "System One API error (302): redirect refused"
    assert elapsed < 5
    assert len(seen) == 1


def test_a_malformed_location_is_still_a_refused_redirect():
    """Review round 1: the ``Location`` is not parsed when redirects are
    refused, so a malformed one cannot turn the 3xx into another error."""
    with server(lambda h, _seen: send(h, 302, b"", Location="http://[::1")) as (
        base,
        seen,
    ):
        result = real(base).classify(served_row(base), CONTEXT, ModelCallOptions())
    assert result["errorMessage"] == "System One API error (302): redirect refused"
    assert len(seen) == 1


# -- review round 2 ------------------------------------------------------------------


def test_the_endpoint_and_its_credentials_come_from_one_config_snapshot(tmp_path):
    """Review round 2: the catalog publishes its config and the derived
    request configs one after the other; a call that lands between them
    must not pair one entry's endpoint with another entry's key."""
    providers = {
        "openrouter": {
            "baseUrl": "https://gateway.example/v1",
            "apiKey": f"{MARK}-gateway-key",
        }
    }
    h = host(tmp_path, key=None, providers=providers)
    # Mid-reload: the derived request configs already name another key.
    from pipy_harness.native.models_json import ProviderRequestConfig

    h.state.catalog.provider_request_configs = {
        "openrouter": ProviderRequestConfig(api_key=f"{MARK}-other-key")
    }
    classify(h)
    (sent,) = h.http.sent
    assert sent.url == "https://gateway.example/v1/systemone"
    assert sent.header("Authorization") == f"Bearer {MARK}-gateway-key"


def test_a_stalled_error_body_reports_the_timeout():
    """Review round 2: a 500 whose body never comes is the timeout, not a
    bare status."""
    release = threading.Event()

    def stall(handler: http.server.BaseHTTPRequestHandler, _seen: list[Seen]) -> None:
        handler.send_response(500)
        handler.send_header("Content-Length", "100")
        handler.end_headers()
        handler.wfile.flush()
        release.wait(10)

    with server(stall) as (base, seen):
        transport = replace(real(base), timeout_seconds=0.5)
        result = transport.classify(served_row(base), CONTEXT, ModelCallOptions())
        release.set()
    assert result["stopReason"] == "error"
    assert result["errorMessage"] == "Request timed out after 500ms"
    assert len(seen) == 1


# -- review round 3 ------------------------------------------------------------------


def _escaped(text: str) -> str:
    """Every character as a JSON ``\\uXXXX`` escape."""
    return "".join(f"\\u{ord(char):04x}" for char in text)


def test_a_dynamically_registered_openrouter_entry_moves_endpoint_and_key(tmp_path):
    """Review round 3: availability reads the merged provider config, which
    includes a dynamically registered provider (Pi ``registerProvider``);
    the classifier reads the same merged entry for its endpoint and key."""
    from pipy_harness.native.models_json import ProviderConfig

    h = host(tmp_path, key=None)
    h.state.catalog.register_provider(
        "openrouter",
        ProviderConfig(base_url="https://dyn.example/v1", api_key=f"{MARK}-dyn-key"),
    )
    assert h.state.provider_configured("openrouter")
    result = classify(h).structured_output
    assert result["stopReason"] == "stop", result.get("errorMessage")
    (sent,) = h.http.sent
    assert sent.url == "https://dyn.example/v1/systemone"
    assert sent.header("Authorization") == f"Bearer {MARK}-dyn-key"


def test_an_escaped_credential_is_found_in_any_json_shape(tmp_path):
    """Review round 3: a credential spelled with ``\\u`` escapes is found in
    a duplicate field (the parser keeps the last one), in a body that is
    not valid JSON, and escaped twice; the reply is refused or withheld."""
    hidden = _escaped(KEY)
    error_bodies = [
        f'{{"error": "{hidden}", "error": "fine"}}',
        f'oops " not json "{hidden}',
        f'{{"error": "{_escaped(hidden)}"}}',
    ]
    for index, body in enumerate(error_bodies):
        root = tmp_path / f"error{index}"
        root.mkdir()
        h = host(root, OperationReply(400, body.encode()))
        message = classify(h).structured_output["errorMessage"]
        assert message == (
            "System One API error (400): response body withheld, it echoes a "
            "request credential"
        ), (index, message)
    # Round 5: a successful reply is checked as kept. A credential in a
    # field the result does not keep never reaches it; one escaped (even
    # twice) inside a kept answer makes the call an error.
    answers = json.dumps(WIRE_ANSWERS)
    success = f'{{"debug": "{hidden}", "debug": "x", "answers": {answers}}}'
    root = tmp_path / "success"
    root.mkdir()
    result = classify(host(root, ok(success.encode()))).structured_output
    assert result["stopReason"] == "stop", result.get("errorMessage")
    assert MARK not in json.dumps(result)
    for depth, spelled in enumerate([hidden, _escaped(hidden)]):
        kept = json.dumps(WIRE_ANSWERS).replace('"success"', f'"{spelled}"', 1)
        root = tmp_path / f"kept{depth}"
        root.mkdir()
        body = f'{{"answers": {kept}}}'.encode()
        result = classify(host(root, ok(body))).structured_output
        assert result["errorMessage"] == (
            "System One API returned a reply that echoes a request credential"
        ), depth
        assert result["answers"] == {}


def test_the_token_of_a_configured_authorization_header_is_a_credential(tmp_path):
    """Review round 3: a configured ``Authorization`` override sends its
    token; the token alone echoed back is a credential echo."""
    providers = {"openrouter": {"headers": {"Authorization": f"Bearer {MARK}-tok"}}}
    h = host(
        tmp_path,
        OperationReply(401, f"token {MARK}-tok rejected".encode()),
        providers=providers,
    )
    result = classify(h).structured_output
    (sent,) = h.http.sent
    assert sent.header("Authorization") == f"Bearer {MARK}-tok"
    assert MARK not in json.dumps(result)


def test_usage_that_carries_a_credential_is_not_kept(tmp_path):
    """Review round 3: a numeric header credential echoed as a token count
    is refused, and the usage built from it is dropped with the answers."""
    pin = "73915824"
    providers = {"openrouter": {"headers": {"X-Pin": pin}}}
    reply = ok(
        {
            "answers": WIRE_ANSWERS,
            "usage": {"input_tokens": int(pin), "output_tokens": 1},
        }
    )
    result = classify(host(tmp_path, reply, providers=providers)).structured_output
    assert result["errorMessage"] == (
        "System One API returned a reply that echoes a request credential"
    )
    assert pin not in json.dumps(result)


# -- review round 4 ------------------------------------------------------------------

WITHHELD_400 = (
    "System One API error (400): response body withheld, it echoes a request credential"
)


def test_an_escaped_credential_behind_many_backslashes_is_found(tmp_path):
    """Review round 4: the escape decoding halves a backslash run per
    level, so a long run before an escaped credential outlasts it; the
    credential's own JSON spellings are checked directly too."""
    tenant = f"ü{MARK}-tenant"
    providers = {"openrouter": {"headers": {"X-Tenant": tenant}}}
    body = ("\\" * 15 + json.dumps(tenant)[1:-1]).encode()
    h = host(tmp_path, OperationReply(400, body), providers=providers)
    assert classify(h).structured_output["errorMessage"] == WITHHELD_400


def test_a_parsed_answer_that_spells_a_credential_is_an_error(tmp_path):
    """Review round 4: a score in exponent notation reads as the digits of
    a numeric header credential once parsed."""
    pin = "73915824"
    providers = {"openrouter": {"headers": {"X-Pin": pin}}}
    answers = {
        **WIRE_ANSWERS,
        "satisfaction": {"type": "score", "score": 0, "confidence": 0.7},
    }
    body = json.dumps({"answers": answers}).replace(
        '"score": 0', '"score": 7.3915824e7'
    )
    result = classify(host(tmp_path, ok(body.encode()), providers=providers))
    output = result.structured_output
    assert output["errorMessage"] == (
        "System One API returned a reply that echoes a request credential"
    )
    assert pin not in json.dumps(output)


def test_a_transport_error_that_echoes_a_credential_is_withheld(tmp_path):
    """Review round 4: a malformed status line can carry an escaped
    credential into the transport's error text."""
    tenant = f"ü{MARK}-tenant"
    providers = {"openrouter": {"headers": {"X-Tenant": tenant}}}
    failure = OperationTransportError(f"BadStatusLine('{json.dumps(tenant)[1:-1]}')")
    result = classify(host(tmp_path, failure, providers=providers)).structured_output
    assert result["stopReason"] == "error"
    assert result["errorMessage"] == (
        "System One API request failed: reason withheld, it echoes a request credential"
    )
    assert MARK not in json.dumps(result)


def test_a_padded_key_is_protected_trimmed_too(tmp_path):
    """Review round 4: a stored key with surrounding whitespace can be
    accepted trimmed; the trimmed key echoed back is a credential echo."""
    h = host(
        tmp_path,
        OperationReply(401, f"token {MARK}-padded rejected".encode()),
        key=f"  {MARK}-padded  ",
    )
    result = classify(h).structured_output
    assert len(h.http.sent) == 1
    assert MARK not in json.dumps(result)


def test_a_refresh_in_progress_keeps_the_gateway_endpoint(tmp_path, monkeypatch):
    """Review round 4: while the catalog rereads ``models.json`` (any
    provider registration refreshes it), a call still sees the published
    gateway entry, never the built-in endpoint with the gateway's key."""
    from pipy_harness.native.models_json import ModelCatalog, ProviderConfig

    providers = {"openrouter": {"baseUrl": "https://gateway.example/v1"}}
    h = host(tmp_path, providers=providers)
    original = ModelCatalog._read_models_json
    during: list[Any] = []

    def read(catalog: ModelCatalog) -> Any:
        if not during:
            during.append(classify(h).structured_output)
        return original(catalog)

    monkeypatch.setattr(ModelCatalog, "_read_models_json", read)
    h.state.catalog.register_provider("other", ProviderConfig(api="openai"))
    assert during and during[0]["stopReason"] == "stop"
    assert [sent.url for sent in h.http.sent] == [
        "https://gateway.example/v1/systemone"
    ]


# -- review round 5: one canonical form ----------------------------------------------


def test_a_credential_escaped_any_number_of_times_is_found(tmp_path):
    """Round 5 simplification: escapes are decoded to a fixed point, so no
    nesting depth and no escaped backslash (``\\u005c``) hides a
    credential."""
    deep = _escaped(KEY)
    for _ in range(6):
        deep = json.dumps(deep)[1:-1]
    chained = _escaped(KEY).replace("\\", "\\u005c").replace("\\u005c", "\\", 1)
    chained = chained.replace("\\", "\\u005c").replace("\\u005c", "\\", 1)
    for index, body in enumerate([deep, f"oops {chained}"]):
        root = tmp_path / str(index)
        root.mkdir()
        h = host(root, OperationReply(400, body.encode()))
        assert classify(h).structured_output["errorMessage"] == WITHHELD_400, index


def test_a_credential_broken_by_separators_is_found(tmp_path):
    """Round 5 simplification: only letters and digits are compared, so a
    credential wrapped across lines (also JSON-escaped, ``\\n``) or with
    changed separators is found."""
    bodies = [
        f"rejected: {KEY[:9]}\n  {KEY[9:]}",
        f"rejected: {KEY.replace('-', '_')}",
        json.dumps({"error": f"rejected: {KEY[:9]}\n{KEY[9:]}"}),
    ]
    for index, body in enumerate(bodies):
        root = tmp_path / str(index)
        root.mkdir()
        h = host(root, OperationReply(401, body.encode()))
        message = classify(h).structured_output["errorMessage"]
        assert message == (
            "System One API error (401): response body withheld, it echoes a "
            "request credential"
        ), (index, message)


def test_a_large_exponent_that_spells_a_credential_is_an_error(tmp_path):
    """Round 5 simplification: a kept score is compared without its
    decimal point and exponent sign, so ``7.3915824e+17`` spells the
    numeric credential too."""
    pin = "73915824"
    providers = {"openrouter": {"headers": {"X-Pin": pin}}}
    answers = {
        **WIRE_ANSWERS,
        "satisfaction": {"type": "score", "score": 0, "confidence": 0.7},
    }
    body = json.dumps({"answers": answers}).replace(
        '"score": 0', '"score": 7.3915824e17'
    )
    output = classify(
        host(tmp_path, ok(body.encode()), providers=providers)
    ).structured_output
    assert output["errorMessage"] == (
        "System One API returned a reply that echoes a request credential"
    )
    assert output["answers"] == {}


def test_a_control_escape_spelled_with_unicode_escapes_is_found(tmp_path):
    """Review round 5: ``\\u005c\\u006e`` decodes to ``\\n``, a line
    break one level down, and drops out like a written ``\\n``; a decoded
    ``n`` after a literal backslash (``\\\\u006e``) still counts as the
    letter."""
    tenant = f"{MARK}-tenant"
    providers = {"openrouter": {"headers": {"X-Tenant": tenant}}}
    bodies = [
        f"rejected: {tenant[:9]}\\u005c\\u006e{tenant[9:]}",
        "rejected: " + tenant.replace("tenant", "te\\\\u006eant"),
    ]
    for index, body in enumerate(bodies):
        root = tmp_path / str(index)
        root.mkdir()
        h = host(root, OperationReply(400, body.encode()), providers=providers)
        assert classify(h).structured_output["errorMessage"] == WITHHELD_400, (
            index,
            body,
        )


def test_a_key_without_letters_or_digits_refuses_no_clean_reply(tmp_path):
    """Review round 6: a key without letters or digits has no canonical
    form and is not compared (a declared limit), so its characters in the
    JSON syntax of a clean reply (``:``) never make the call an error."""
    reply = ok(
        {"answers": WIRE_ANSWERS, "usage": {"input_tokens": 3, "output_tokens": 1}}
    )
    result = classify(host(tmp_path, reply, key=":")).structured_output
    assert result["stopReason"] == "stop", result.get("errorMessage")
    assert result["answers"] == ANSWERS
    assert result["usage"]["input"] == 3
