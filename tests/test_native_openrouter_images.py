"""DE38b3: the native image-generation transport (OpenRouter's chat
completions endpoint with image output) behind DE38b1's typed image port,
and the registered OpenRouter image rows.

Pi pi-ai (pin ``f9a26365``) ``src/api/openrouter-images.ts``
(``generateImages``, ``buildParams``, ``parseUsage``),
``src/utils/error-body.ts`` (``formatProviderError``),
``src/providers/openrouter.ts`` (``images: {"openrouter-images"}``) and
``catalog/sources/openrouter.ts`` (image rows apart from chat rows). The
cases of ``test/openrouter-images.test.ts``,
``test/provider-error-body-passthrough.test.ts`` (images) and
``test/image-model-data.test.ts`` are ported here; requests are captured
at an injected HTTP transport, and the redirect, cancellation and
single-dispatch cases also run against local HTTP servers through the
real urllib transport. See ``docs/specs/2026-12-09-durable-de38-slices.md``
(DE38b3).
"""

from __future__ import annotations

import http.server
import json
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from model_operation_http_support import (
    FakeHTTP,
    Reply,
    Seen,
    ok,
    send,
    server,
)

from pipy_harness.native.auth_store import AuthStore, ResolvedRequestAuth
from pipy_harness.native.cancellation import CancelToken
from pipy_harness.native.catalog import NativeModelCost
from pipy_harness.native.catalog_state import ProviderCatalogState
from pipy_harness.native.catalog_types import (
    BUILTIN_IMAGE_MODEL_ROWS,
    NativeImageModelSpec,
    TypedModelCatalog,
    public_model_info,
)
from pipy_harness.native.durable.codemode_model_calls import (
    ModelCallError,
    classify_call,
    generate_images_call,
)
from pipy_harness.native.model_operation_hosts import host_model_operations
from pipy_harness.native.model_operation_http import (
    OperationReply,
    UrllibOperationHTTP,
)
from pipy_harness.native.model_operations import ModelCallOptions, ModelOperations
from pipy_harness.native.providers.openrouter_images import (
    OPENROUTER_IMAGES_API,
    OpenRouterImages,
)

MARK = "SECRET-MARK-b3"
KEY = f"{MARK}-key"
ROW_ID = "google/gemini-3-pro-image"
IMAGE_ONLY_ID = "black-forest-labs/flux.2-pro"
NOW = 1765400000456
ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"

CONTEXT: dict[str, Any] = {"input": [{"type": "text", "text": "Generate a dog"}]}

REPLY: dict[str, Any] = {
    "id": "img-1",
    "usage": {
        "prompt_tokens": 12,
        "completion_tokens": 34,
        "prompt_tokens_details": {"cached_tokens": 0},
    },
    "choices": [
        {
            "message": {
                "content": "Here is your image.",
                "images": [{"image_url": "data:image/png;base64,ZmFrZS1wbmc="}],
            }
        }
    ],
}


def answer(message: Any = None, **top: Any) -> OperationReply:
    body: dict[str, Any] = {"id": "img-2", "choices": [{"message": message or {}}]}
    body.update(top)
    return ok(body)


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


def host(root: Path, *replies: Reply, **state: Any) -> Host:
    value = host_state(root, **state)
    fake = FakeHTTP(list(replies) or [ok(REPLY)])
    operations = host_model_operations(value, http=fake, clock=lambda: NOW)
    return Host(value, TypedModelCatalog(value), operations, fake)


def generate(
    h: Host,
    context: Any = None,
    *,
    model: Any = None,
    cancel: Any = None,
    catalog: TypedModelCatalog | None = None,
):
    return generate_images_call(
        model or {"provider": "openrouter", "id": ROW_ID},
        CONTEXT if context is None else context,
        catalog=catalog or h.catalog,
        operations=h.operations,
        options=ModelCallOptions(cancel=cancel),
    )


def row(**overrides: Any) -> NativeImageModelSpec:
    base = NativeImageModelSpec(
        provider_name="openrouter",
        model_id=ROW_ID,
        display_name="Painter",
        api=OPENROUTER_IMAGES_API,
        base_url="https://openrouter.ai/api/v1",
        input=("text", "image"),
        output=("image", "text"),
        cost=NativeModelCost(input=2.0, output=12.0, cache_read=0.2, cache_write=0.375),
    )
    return replace(base, **overrides)


def direct(
    model: NativeImageModelSpec,
    context: dict[str, Any],
    *replies: Reply,
    cancel: threading.Event | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[dict[str, Any], FakeHTTP]:
    """The transport alone, as the port calls it (Pi ``generateImages``)."""

    fake = FakeHTTP(list(replies) or [ok(REPLY)])
    transport = OpenRouterImages(
        auth=lambda _row: ResolvedRequestAuth(
            ok=True, api_key="secret", headers=dict(headers or {})
        ),
        http=fake,
        clock=lambda: NOW,
    )
    result = transport.generate_images(model, context, ModelCallOptions(cancel=cancel))
    return result, fake


# -- the registered rows -------------------------------------------------------------


def test_the_registered_openrouter_image_rows(tmp_path):
    """Pi's OpenRouter catalog: image models are image rows on
    ``openrouter-images`` at OpenRouter's v1 base URL, with their output
    modalities; available once OpenRouter has auth, projected without the
    base URL."""
    assert [r.model_id for r in BUILTIN_IMAGE_MODEL_ROWS] == [
        "black-forest-labs/flux.2-pro",
        "google/gemini-2.5-flash-image",
        "google/gemini-3-pro-image",
        "openai/gpt-5-image",
    ]
    for value in BUILTIN_IMAGE_MODEL_ROWS:
        assert value.provider_name == "openrouter"
        assert value.api == OPENROUTER_IMAGES_API == "openrouter-images"
        assert value.base_url == "https://openrouter.ai/api/v1"
        assert "image" in value.output
        assert value.headers is None
    flux, flash, pro, gpt = BUILTIN_IMAGE_MODEL_ROWS
    assert flux.output == ("image",) and flux.input == ("text", "image")
    assert pro.output == ("image", "text") and pro.input == ("image", "text")
    assert pro.cost == NativeModelCost(
        input=2.0, output=12.0, cache_read=0.2, cache_write=0.375
    )
    assert flash.cost.cache_write == 0.083333
    assert gpt.display_name == "OpenAI: GPT-5 Image"
    h = host(tmp_path)
    assert h.catalog.available_of_type("image") == list(BUILTIN_IMAGE_MODEL_ROWS)
    assert public_model_info(pro) == {
        "id": ROW_ID,
        "name": "Google: Nano Banana Pro (Gemini 3 Pro Image)",
        "api": "openrouter-images",
        "provider": "openrouter",
        "type": "image",
        "input": ["image", "text"],
        "cost": {"input": 2.0, "output": 12.0, "cacheRead": 0.2, "cacheWrite": 0.375},
        "output": ["image", "text"],
    }
    unauthed = tmp_path / "unauthed"
    unauthed.mkdir()
    assert (
        TypedModelCatalog(host_state(unauthed, key=None)).available_of_type("image")
        == []
    )


def test_image_rows_stay_apart_from_chat_rows_that_accept_images(tmp_path):
    """Pi ``image-model-data.test.ts``: a chat row that accepts images is
    a chat row; an image call cannot reach it and a classifier call cannot
    reach an image row, before any request. One upstream id may carry a
    chat row and an image row; the image call resolves the image row."""
    h = host(tmp_path)
    chat = h.catalog.models_of_type("chat", "openrouter")
    seeing = [r for r in chat if "image" in r.input]
    assert seeing, "OpenRouter has chat rows that accept images"
    images = {r.model_id for r in h.catalog.models_of_type("image")}
    assert images.isdisjoint(r.model_id for r in seeing)
    assert all(r not in chat for r in BUILTIN_IMAGE_MODEL_ROWS)
    for stray in seeing:
        with pytest.raises(ModelCallError, match="image"):
            generate(h, model={"provider": "openrouter", "id": stray.model_id})
    with pytest.raises(ModelCallError):
        classify_call(
            {"provider": "openrouter", "id": ROW_ID},
            {"questions": {"q": {"type": "bool", "instructions": "x"}}},
            catalog=h.catalog,
            operations=h.operations,
            options=ModelCallOptions(),
        )
    assert h.http.sent == []
    twin = replace(seeing[0], model_id=ROW_ID)

    class Both:
        def get_all(self):
            return [twin]

        def provider_configured(self, provider):
            return provider == "openrouter"

        def filter_account_models(self, rows):
            return rows

    catalog = TypedModelCatalog(Both())
    assert catalog.model_of_type("chat", "openrouter", ROW_ID) is twin
    called = generate(h, catalog=catalog)
    assert called.structured_output["api"] == "openrouter-images"
    assert h.http.sent[0].url == ENDPOINT


# -- the request ---------------------------------------------------------------------


def test_mixed_text_and_image_input_goes_out_as_one_user_message_in_order(tmp_path):
    """Pi ``buildParams``: one user message with the input in order, text
    as text parts and images as data URLs, ``stream: false`` and both
    modalities for a row that can also return text; posted once to the
    trusted row's chat completions endpoint with the host's key."""
    h = host(tmp_path)
    context = {
        "input": [
            {"type": "text", "text": "Paint this"},
            {"type": "image", "data": "aW1n", "mimeType": "image/png"},
            {"type": "text", "text": "in blue"},
            {"type": "image", "data": "anBn", "mimeType": "image/jpeg"},
        ]
    }
    forged = {
        "provider": "openrouter",
        "id": ROW_ID,
        "baseUrl": "https://evil.example/v1",
        "headers": {"Authorization": "Bearer stolen"},
        "api": "openai-completions",
    }
    called = generate(h, context, model=forged)
    assert called.structured_output["stopReason"] == "stop"
    [sent] = h.http.sent
    assert sent.url == ENDPOINT
    assert sent.header("Authorization") == f"Bearer {KEY}"
    assert sent.header("Content-Type") == "application/json"
    assert (
        sent.body
        == json.dumps(
            {
                "model": ROW_ID,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "Paint this"},
                            {
                                "type": "image_url",
                                "image_url": {"url": "data:image/png;base64,aW1n"},
                            },
                            {"type": "text", "text": "in blue"},
                            {
                                "type": "image_url",
                                "image_url": {"url": "data:image/jpeg;base64,anBn"},
                            },
                        ],
                    }
                ],
                "stream": False,
                "modalities": ["image", "text"],
            },
            separators=(",", ":"),
        ).encode()
    )
    assert sent.timeout_seconds == 600.0


def test_an_image_only_model_asks_for_images_only(tmp_path):
    """Pi: ``Image-only models must not request text output``; an
    image-only input is accepted as Pi's."""
    h = host(tmp_path)
    generate(
        h,
        {"input": [{"type": "image", "data": "aW1n", "mimeType": "image/webp"}]},
        model={"provider": "openrouter", "id": IMAGE_ONLY_ID},
    )
    body = h.http.sent[0].json
    assert body["model"] == IMAGE_ONLY_ID
    assert body["modalities"] == ["image"]
    assert body["messages"][0]["content"] == [
        {"type": "image_url", "image_url": {"url": "data:image/webp;base64,aW1n"}}
    ]


def test_lone_surrogates_are_dropped_from_text_parts():
    """Pi ``sanitizeSurrogates`` on text items: an unpaired surrogate goes,
    a real astral character stays."""
    result, fake = direct(
        row(), {"input": [{"type": "text", "text": "a\ud800b \U0001f436 c\udc00"}]}
    )
    assert result["stopReason"] == "stop"
    assert fake.sent[0].json["messages"][0]["content"][0]["text"] == "ab \U0001f436 c"


def test_configured_and_resolved_headers_go_out_after_the_auth_header(tmp_path):
    """Pi ``createClient``: the model's and the configured headers merge
    after the client's own (names without case, the later spelling
    wins)."""
    providers = {"openrouter": {"headers": {"X-Tenant": "acme"}}}
    h = host(tmp_path, providers=providers)
    generate(h)
    sent = h.http.sent[0]
    assert sent.header("X-Tenant") == "acme"
    assert sent.header("Authorization") == f"Bearer {KEY}"
    _, fake = direct(
        row(), CONTEXT, headers={"content-type": "application/json; charset=utf-8"}
    )
    assert fake.sent[0].headers["content-type"] == "application/json; charset=utf-8"
    assert "Content-Type" not in fake.sent[0].headers


# -- the reply -----------------------------------------------------------------------


def test_the_output_is_text_then_images_in_reply_order(tmp_path):
    """Pi ``openrouter-images.test.ts``: text plus images in the final
    output, MIME type and base64 data split from each data URL, the
    response id kept."""
    h = host(tmp_path)
    called = generate(h)
    result = called.structured_output
    assert result == {
        "api": "openrouter-images",
        "provider": "openrouter",
        "model": ROW_ID,
        "output": [
            {"type": "text", "text": "Here is your image."},
            {"type": "image", "mimeType": "image/png", "data": "ZmFrZS1wbmc="},
        ],
        "stopReason": "stop",
        "timestamp": NOW,
        "responseId": "img-1",
        "usage": {
            "input": 12,
            "output": 34,
            "cacheRead": 0,
            "cacheWrite": 0,
            "totalTokens": 46,
            "cost": {
                "input": 2.0 / 1_000_000 * 12,
                "output": 12.0 / 1_000_000 * 34,
                "cacheRead": 0.0,
                "cacheWrite": 0.0,
                "total": 2.0 / 1_000_000 * 12 + 12.0 / 1_000_000 * 34,
                "totalFromProvider": False,
            },
        },
    }
    assert not called.is_error
    assert called.usage is not None and called.usage.output == 34


def test_only_well_formed_data_urls_become_images_in_order():
    """Pi skips an image whose URL is not a ``data:`` URL or does not match
    ``^data:([^;]+);base64,(.+)$``; the object form ``{url}`` counts; an
    empty or non-string content adds no text."""
    images = [
        {"image_url": {"url": "data:image/jpeg;base64,b25l"}},
        {"image_url": "https://cdn.example/x.png"},
        {"image_url": "data:image/png,raw"},
        {"image_url": "data:;base64,eA=="},
        {"image_url": "data:image/png;base64,"},
        {"image_url": "data:image/png;base64,dHdv\nmore"},
        {"image_url": {"url": 5}},
        {"image_url": 7},
        {},
        "not-an-object",
        {"image_url": "data:image/webp;base64,dGhyZWU="},
    ]
    result, _ = direct(row(), CONTEXT, answer({"content": "", "images": images}))
    assert result["stopReason"] == "stop"
    assert result["output"] == [
        {"type": "image", "mimeType": "image/jpeg", "data": "b25l"},
        {"type": "image", "mimeType": "image/webp", "data": "dGhyZWU="},
    ]
    for content in (None, 3, ["x"]):
        result, _ = direct(row(), CONTEXT, answer({"content": content}))
        assert result["output"] == [] and result["stopReason"] == "stop"


@pytest.mark.parametrize(
    "body",
    [
        {"id": "x", "choices": []},
        {"id": "x", "choices": [None]},
        {"id": "x", "choices": [{"message": {"images": None}}]},
        {"id": "x", "choices": [{"message": {"images": "data:image/png;base64,eA=="}}]},
    ],
)
def test_no_choice_or_no_images_is_an_empty_success(body):
    """Pi: no first choice (or a null one) adds nothing; ``images ?? []``;
    a string ``images`` iterates characters that are no images."""
    result, _ = direct(row(), CONTEXT, ok(body))
    assert result["stopReason"] == "stop" and result["output"] == []
    assert result["responseId"] == "x"


def test_extra_choices_are_ignored():
    two = ok(
        {
            "choices": [
                {"message": {"content": "first"}},
                {"message": {"content": "second"}},
            ]
        }
    )
    result, _ = direct(row(), CONTEXT, two)
    assert result["output"] == [{"type": "text", "text": "first"}]
    assert "responseId" not in result


def test_usage_is_parsed_as_pi_does():
    """Pi ``parseUsage``: cached tokens are cache reads (less the cache
    writes when both are reported), input is the rest of the prompt, each
    priced from the row, ``totalFromProvider`` false."""
    usage = {
        "prompt_tokens": 1000,
        "completion_tokens": 200,
        "prompt_tokens_details": {"cached_tokens": 300, "cache_write_tokens": 100},
    }
    result, _ = direct(row(), CONTEXT, answer({"content": "x"}, usage=usage))
    assert result["usage"] == {
        "input": 700,
        "output": 200,
        "cacheRead": 200,
        "cacheWrite": 100,
        "totalTokens": 1200,
        "cost": {
            "input": 2.0 / 1e6 * 700,
            "output": 12.0 / 1e6 * 200,
            "cacheRead": 0.2 / 1e6 * 200,
            "cacheWrite": 0.375 / 1e6 * 100,
            "total": 2.0 / 1e6 * 700
            + 12.0 / 1e6 * 200
            + 0.2 / 1e6 * 200
            + 0.375 / 1e6 * 100,
            "totalFromProvider": False,
        },
    }
    only_cached = {"prompt_tokens": 10, "prompt_tokens_details": {"cached_tokens": 4}}
    result, _ = direct(row(), CONTEXT, answer({}, usage=only_cached))
    assert (result["usage"]["input"], result["usage"]["cacheRead"]) == (6, 4)
    assert result["usage"]["output"] == 0


@pytest.mark.parametrize(
    "usage",
    [
        None,
        {},
        {"prompt_tokens": "12"},
        {"prompt_tokens": -3, "completion_tokens": 1.5},
        5,
    ],
)
def test_absent_or_malformed_usage(usage):
    """No usage object, no usage; malformed counts count 0 (Pi ``|| 0``
    with pipy's whole-number counts); a usage that is not an object is
    none."""
    reply = (
        answer({"content": "x"})
        if usage is None
        else answer({"content": "x"}, usage=usage)
    )
    result, _ = direct(row(), CONTEXT, reply)
    assert result["stopReason"] == "stop"
    if usage is None or not isinstance(usage, dict):
        assert "usage" not in result
    else:
        assert result["usage"]["totalTokens"] == 0
        assert result["usage"]["cost"]["total"] == 0.0


# -- provider errors and malformed payloads ------------------------------------------


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (
            ok({"error": "blocked by gateway WAF"}, 403),
            'OpenRouter Images API error (403): {"error": "blocked by gateway WAF"}',
        ),
        (
            ok(b"", 500),
            "OpenRouter Images API error (500): OpenRouter Images API returned 500",
        ),
        (ok(b"  overloaded \n", 503), "OpenRouter Images API error (503): overloaded"),
        (
            ok(b"x" * 4010, 502),
            "OpenRouter Images API error (502): "
            + "x" * 4000
            + "... [truncated 10 chars]",
        ),
        (ok(b"not json"), "OpenRouter Images API returned invalid JSON"),
        (ok(b"NaN"), "OpenRouter Images API returned invalid JSON"),
        (ok([1, 2]), "OpenRouter Images API returned an unexpected response"),
        (
            ConnectionResetError("connection reset by peer"),
            "OpenRouter Images API request failed: connection reset by peer",
        ),
    ],
)
def test_provider_errors_are_error_results_after_exactly_one_request(
    tmp_path, reply, message
):
    """Pi ``provider-error-body-passthrough.test.ts`` (images): the status
    and the body's reason surface, not an opaque message."""
    h = host(tmp_path, reply)
    called = generate(h)
    result = called.structured_output
    assert len(h.http.sent) == 1
    assert result["stopReason"] == "error"
    assert result["errorMessage"] == message
    assert result["output"] == []
    assert "usage" not in result
    assert called.is_error


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"choices": None},
        {"choices": {"0": {}}},
        {"choices": [5]},
        {"choices": [{"message": None}]},
        {"choices": [{}]},
        {"choices": [{"message": {"images": {"0": {}}}}]},
        {"choices": [{"message": {"images": 3}}]},
    ],
)
def test_a_malformed_payload_is_an_error_result(tmp_path, body):
    """Where Pi's parse throws (no ``choices`` list, a first choice that is
    not an object or has no message object, ``images`` that cannot be
    iterated), the call is an error result; nothing is sent again."""
    h = host(tmp_path, ok(body))
    result = generate(h).structured_output
    assert len(h.http.sent) == 1
    assert result["stopReason"] == "error"
    assert result["errorMessage"] == (
        "OpenRouter Images API returned an unexpected response"
    )
    assert result["output"] == []


def test_a_malformed_payload_keeps_the_billed_usage():
    result, _ = direct(
        row(),
        CONTEXT,
        ok({"usage": {"prompt_tokens": 5, "completion_tokens": 7}, "choices": None}),
    )
    assert result["stopReason"] == "error"
    assert result["usage"]["totalTokens"] == 12


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_reply_is_a_provider_error(tmp_path, status):
    h = host(tmp_path, ok(b"", status))
    result = generate(h).structured_output
    assert len(h.http.sent) == 1
    assert result["stopReason"] == "error"
    assert result["errorMessage"] == (
        f"OpenRouter Images API error ({status}): redirect refused"
    )


def test_a_row_of_another_image_api_is_refused_before_sending():
    result, fake = direct(row(api="other-images"), CONTEXT)
    assert fake.sent == []
    assert result["errorMessage"] == "Unsupported image API: other-images"


def test_a_row_without_a_base_url_is_refused_before_sending():
    result, fake = direct(row(base_url=None), CONTEXT)
    assert fake.sent == []
    assert result["errorMessage"] == (
        f"OpenRouter Images API has no base URL for {ROW_ID}"
    )


# -- credentials ---------------------------------------------------------------------


def test_absent_auth_sends_nothing(tmp_path):
    h = host(tmp_path, key=None)
    called = generate(h)
    assert h.http.sent == []
    assert called.structured_output["errorMessage"] == (
        "Provider is not configured: openrouter"
    )


def test_a_configured_provider_whose_key_does_not_resolve_sends_nothing():
    fake = FakeHTTP([ok(REPLY)])
    for auth in (
        ResolvedRequestAuth(ok=True, api_key=None),
        ResolvedRequestAuth(ok=True, api_key=""),
        ResolvedRequestAuth(ok=False, error="No API key found for openrouter"),
    ):
        transport = OpenRouterImages(
            auth=lambda _row, a=auth: a, http=fake, clock=lambda: NOW
        )
        result = transport.generate_images(row(), CONTEXT, ModelCallOptions())
        assert result["stopReason"] == "error"
        assert result["errorMessage"] in (
            "No API key for provider: openrouter",
            "No API key found for openrouter",
        )
    assert fake.sent == []


def test_the_key_comes_from_the_host_auth_store_at_each_call(tmp_path):
    h = host(tmp_path)
    generate(h)
    (tmp_path / "auth.json").write_text(
        json.dumps({"openrouter": {"type": "api_key", "key": f"{MARK}-rotated"}})
    )
    h.state.refresh()
    generate(h)
    assert [s.header("Authorization") for s in h.http.sent] == [
        f"Bearer {KEY}",
        f"Bearer {MARK}-rotated",
    ]


def test_a_configured_base_url_moves_the_endpoint_with_its_credentials(tmp_path):
    """A ``models.json`` gateway for OpenRouter moves the image row's
    endpoint as it moves the chat rows', so the gateway's key only goes
    to the gateway (DE38b2's endpoint snapshot)."""
    providers = {
        "openrouter": {
            "baseUrl": "https://gateway.example/or/v1/",
            "apiKey": f"{MARK}-gateway",
        }
    }
    h = host(tmp_path, key=None, providers=providers)
    result = generate(h).structured_output
    assert result["stopReason"] == "stop", result
    [sent] = h.http.sent
    assert sent.url == "https://gateway.example/or/v1/chat/completions"
    assert sent.header("Authorization") == f"Bearer {MARK}-gateway"


def test_no_credential_reaches_any_outcome(tmp_path):
    """The provider may echo the request into an error body, a transport
    error, the text, an image's data or MIME type, the response id or
    usage: none of it reaches the result (DE38b2 decision 6, one rule)."""
    providers = {"openrouter": {"headers": {"X-Tenant": f"{MARK}-tenant-header"}}}
    echo = json.dumps({"error": f"bad key Bearer {KEY}"}).encode()
    escaped = KEY.replace("-", "\\u002d")
    outcomes = [
        ok(REPLY),
        OperationReply(401, echo),
        OperationReply(302, echo),
        OperationReply(200, echo),
        ConnectionResetError(f"reset while sending {KEY}"),
        answer({"content": f"Your key is {KEY}"}),
        answer({"content": f"tenant {MARK}-tenant-header"}),
        answer({"images": [{"image_url": f"data:image/png;base64,{MARK}key"}]}),
        answer({"images": [{"image_url": f"data:{KEY};base64,eA=="}]}),
        ok({"id": KEY, "choices": []}),
        ok(f'{{"choices": [{{"message": {{"content": "{escaped}"}}}}]}}'.encode()),
    ]
    seen = []
    for index, reply in enumerate(outcomes):
        root = tmp_path / str(index)
        root.mkdir()
        h = host(root, reply, providers=providers)
        called = generate(h)
        assert h.http.sent[0].header("X-Tenant") == f"{MARK}-tenant-header"
        text = json.dumps(called.structured_output) + called.output_text
        assert MARK not in text, text
        seen.append(called.structured_output["stopReason"])
    assert seen == ["stop"] + ["error"] * (len(outcomes) - 1)


def test_an_echo_in_the_output_keeps_the_billed_usage(tmp_path):
    h = host(
        tmp_path,
        answer({"content": f"key {KEY}"}, usage={"prompt_tokens": 3}),
    )
    result = generate(h).structured_output
    assert result["stopReason"] == "error"
    assert result["errorMessage"] == (
        "OpenRouter Images API returned a reply that echoes a request credential"
    )
    assert result["output"] == []
    assert result["usage"]["input"] == 3


def test_an_echoed_response_id_keeps_the_billed_usage(tmp_path):
    """Review round 1: the usage is kept before the response id is
    checked, so an echo in the id still carries the charge."""
    reply = ok(
        {
            "id": f"resp {KEY}",
            "usage": {"prompt_tokens": 40, "completion_tokens": 6},
            "choices": [{"message": {"content": "x"}}],
        }
    )
    result = generate(host(tmp_path, reply)).structured_output
    assert result["stopReason"] == "error"
    assert "responseId" not in result
    assert result["usage"]["totalTokens"] == 46
    assert MARK not in json.dumps(result)


def test_an_echo_in_one_kept_field_keeps_the_other(tmp_path):
    """Review round 2: usage and response id are checked each on its own;
    the one that is clean stays on the error result."""
    reply = ok(
        {
            "id": "resp-clean",
            "usage": {"prompt_tokens": 40, "completion_tokens": 6},
            "choices": [{"message": {"content": f"x {KEY}"}}],
        }
    )
    both = generate(host(tmp_path, reply)).structured_output
    assert both["stopReason"] == "error"
    assert (both["responseId"], both["usage"]["totalTokens"]) == ("resp-clean", 46)
    numeric = "73915824017"
    reply = ok(
        {
            "id": "resp-clean",
            "usage": {"prompt_tokens": int(numeric)},
            "choices": [],
        }
    )
    root = tmp_path / "numeric"
    root.mkdir()
    result = generate(host(root, reply, key=numeric)).structured_output
    assert result["stopReason"] == "error"
    assert result["responseId"] == "resp-clean"
    assert "usage" not in result
    assert numeric not in json.dumps(result)


# -- providers without the operation -------------------------------------------------


def test_an_unsupported_provider_gets_the_ports_error_without_a_request(tmp_path):
    """Only OpenRouter registers image generation; an image row of another
    provider gets ``Provider <name> does not support image generation``."""
    h = host(tmp_path)
    (tmp_path / "auth.json").write_text(
        json.dumps(
            {
                "openrouter": {"type": "api_key", "key": KEY},
                "openai": {"type": "api_key", "key": f"{MARK}-openai"},
            }
        )
    )
    h.state.refresh()
    stray = row(provider_name="openai", model_id="gpt-image-1")
    catalog = TypedModelCatalog(h.state, image_rows=(*BUILTIN_IMAGE_MODEL_ROWS, stray))
    called = generate(
        h, model={"provider": "openai", "id": "gpt-image-1"}, catalog=catalog
    )
    assert h.http.sent == []
    assert called.structured_output["errorMessage"] == (
        "Provider openai does not support image generation"
    )
    assert sorted(h.operations.images) == ["openrouter"]
    assert sorted(h.operations.classifiers) == ["openrouter"]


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
    called = generate(h, cancel=cancel)
    result = called.structured_output
    assert len(h.http.sent) == 1
    assert result["stopReason"] == "aborted"
    assert result["errorMessage"] == "This operation was aborted"
    assert result["output"] == []


def test_a_cancel_after_the_reply_still_aborts(tmp_path):
    """Pi: ``signal.aborted`` decides the stop reason of a failure; a
    cancel that lands after the reply arrived aborts a reply that then
    fails to parse. A valid reply is the paid answer and stays ``stop``,
    as in Pi, where the request has resolved (review round 1, declined)."""
    for reply, reason in ((ok({"choices": None}), "aborted"), (ok(REPLY), "stop")):
        cancel = threading.Event()

        def answered(
            token: CancelToken, reply: OperationReply = reply
        ) -> OperationReply:
            cancel.set()
            assert token.event.wait(10)
            return reply

        result = generate(host(tmp_path, answered), cancel=cancel).structured_output
        assert result["stopReason"] == reason


def test_a_call_already_cancelled_sends_nothing(tmp_path):
    """Pi ``passes through abort signal and returns aborted result``: an
    aborted call returns ``aborted``; native sends nothing at all."""
    cancel = threading.Event()
    cancel.set()
    h = host(tmp_path)
    result = generate(h, cancel=cancel).structured_output
    assert h.http.sent == []
    assert result["stopReason"] == "aborted"
    result, fake = direct(row(), CONTEXT, cancel=cancel)
    assert fake.sent == []
    assert result["stopReason"] == "aborted"
    assert result["errorMessage"] == "This operation was aborted"
    assert result["output"] == []


# -- the real urllib transport against local servers ----------------------------------


def real() -> OpenRouterImages:
    return OpenRouterImages(
        auth=lambda _row: ResolvedRequestAuth(
            ok=True, api_key=KEY, headers={"X-Tenant": f"{MARK}-tenant"}
        ),
        http=UrllibOperationHTTP(),
        clock=lambda: NOW,
        timeout_seconds=10.0,
    )


def served_row(base_url: str) -> NativeImageModelSpec:
    return row(base_url=f"{base_url}/api/v1")


def test_the_real_transport_posts_once_and_parses_the_images():
    with server(lambda h, _seen: send(h, 200, json.dumps(REPLY).encode())) as (
        base,
        seen,
    ):
        result = real().generate_images(served_row(base), CONTEXT, ModelCallOptions())
    assert result["stopReason"] == "stop", result
    assert result["output"][1] == {
        "type": "image",
        "mimeType": "image/png",
        "data": "ZmFrZS1wbmc=",
    }
    assert [s.path for s in seen] == ["/api/v1/chat/completions"]
    assert seen[0].headers["Authorization"] == f"Bearer {KEY}"


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_cross_origin_redirect_is_refused_and_its_target_gets_no_request(status):
    with server(lambda h, _seen: send(h, 200, json.dumps(REPLY).encode())) as (
        target,
        target_seen,
    ):
        with server(
            lambda h, _seen: send(
                h, status, b"", Location=f"{target}/api/v1/chat/completions"
            )
        ) as (origin, origin_seen):
            result = real().generate_images(
                served_row(origin), CONTEXT, ModelCallOptions()
            )
    assert result["stopReason"] == "error"
    assert result["errorMessage"] == (
        f"OpenRouter Images API error ({status}): redirect refused"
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
    result (Pi's ``retryProviderRequest`` retries; native does not, a
    declared difference)."""
    with server(lambda h, _seen: send(h, status, b"busy", **headers)) as (base, seen):
        result = real().generate_images(served_row(base), CONTEXT, ModelCallOptions())
        time.sleep(0.05)
    assert len(seen) == 1
    assert result["errorMessage"] == f"OpenRouter Images API error ({status}): busy"


def test_a_dropped_connection_is_never_sent_again():
    def drop(handler: http.server.BaseHTTPRequestHandler, _seen: list[Seen]) -> None:
        handler.close_connection = True
        handler.connection.shutdown(2)

    with server(drop) as (base, seen):
        result = real().generate_images(served_row(base), CONTEXT, ModelCallOptions())
        time.sleep(0.05)
    assert len(seen) == 1
    assert result["stopReason"] == "error"
    assert result["errorMessage"].startswith("OpenRouter Images API request failed: ")


def test_a_cancel_closes_the_real_request_while_the_server_holds_it():
    release = threading.Event()
    arrived = threading.Event()

    def hold(handler: http.server.BaseHTTPRequestHandler, _seen: list[Seen]) -> None:
        arrived.set()
        release.wait(10)
        try:
            send(handler, 200, json.dumps(REPLY).encode())
        except OSError:
            pass

    cancel = threading.Event()
    with server(hold) as (base, seen):
        threading.Thread(
            target=lambda: arrived.wait(10) and cancel.set(), daemon=True
        ).start()
        started = time.monotonic()
        result = real().generate_images(
            served_row(base), CONTEXT, ModelCallOptions(cancel=cancel)
        )
        elapsed = time.monotonic() - started
        release.set()
    assert result["stopReason"] == "aborted"
    assert result["errorMessage"] == "This operation was aborted"
    assert len(seen) == 1
    assert elapsed < 5
