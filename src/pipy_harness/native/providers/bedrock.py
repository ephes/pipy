"""Amazon Bedrock provider for the native pipy runtime.

This provider targets Claude on Bedrock via the InvokeModel endpoint, which
takes an Anthropic Messages shaped body wrapped with the Bedrock-specific
`anthropic_version` field. Auth uses AWS Signature Version 4, implemented in
pure stdlib (`hmac`, `hashlib`, `urllib`) so the harness avoids a `boto3`
runtime dependency.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import urllib.error
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pipy_harness.capture import sanitize_text
from pipy_harness.models import HarnessStatus
from pipy_harness.native._provider_helpers import (
    failed_provider_result,
    serialize_tool_for_anthropic,
    utc_now,
)
from pipy_harness.native.cancellation import CancelToken
from pipy_harness.native.http import (
    DEFAULT_IDLE_TIMEOUT_SECONDS,
    JsonHTTPClient,
    ProviderHTTPError,
    UrllibJsonHTTPClient,
    decode_json_object,
)
from pipy_harness.native.http import (
    JsonResponse as JsonResponse,
)
from pipy_harness.native.models import ProviderRequest, ProviderResult
from pipy_harness.native.provider import StreamChunkSink, apply_provider_headers
from pipy_harness.native.providers.anthropic_messages import (
    ANTHROPIC_ADAPTIVE_EFFORT,
    ANTHROPIC_DEFAULT_THINKING_BUDGET,
    ANTHROPIC_THINKING_BUDGETS,
    ANTHROPIC_THINKING_DISPLAY_DEFAULT,
)
from pipy_harness.native.providers.anthropic_messages_wire import (
    anthropic_cache_control,
    apply_last_user_cache_breakpoint,
    messages_payload,
    parse_response,
    system_blocks,
)
from pipy_harness.native.providers.openai_prompt_cache import resolve_cache_retention
from pipy_harness.native.providers.output_limit import output_limit, thinking_budget
from pipy_harness.native.providers.replay_content import ReplayTarget

# The catalog API of these rows, recorded on each answer for replay. pipy
# sends the Anthropic Messages body over InvokeModel, so thinking replays
# with the Anthropic rules.
BEDROCK_API = "amazon-bedrock"

BEDROCK_ENDPOINT_TEMPLATE = (
    "https://bedrock-runtime.{region}.amazonaws.com/model/{model_id}/invoke"
)
BEDROCK_ANTHROPIC_VERSION = "bedrock-2023-05-31"
BEDROCK_DEFAULT_MAX_TOKENS = 4096
BEDROCK_SIGV4_SERVICE = "bedrock"
BEDROCK_SIGV4_ALGORITHM = "AWS4-HMAC-SHA256"
# Headers SigV4 owns; a custom header must never collide with these when merged
# into the signed request (Pi filters the same set before signing).
_BEDROCK_RESERVED_HEADERS = frozenset({"authorization", "host"})
# Pi's bedrock runtime adaptive-thinking list (bedrock-converse-stream.ts:764-775),
# matched on the lowered id and on its ``[\s_.:]+ -> -`` normalized form. Unlike
# the anthropic-messages generator predicate it has no dotted or Mythos forms.
BEDROCK_ADAPTIVE_MODEL_MARKERS = (
    "opus-4-6",
    "opus-4-7",
    "opus-4-8",
    "opus-5",
    "sonnet-4-6",
    "sonnet-5",
    "fable-5",
)
_BEDROCK_ID_SEPARATORS = re.compile(r"[\s_.:]+")


def bedrock_supports_adaptive_thinking(model_id: str) -> bool:
    """Pi's bedrock ``supportsAdaptiveThinking`` over the model id candidates."""

    lowered = model_id.lower()
    candidates = (lowered, _BEDROCK_ID_SEPARATORS.sub("-", lowered))
    return any(
        marker in candidate
        for candidate in candidates
        for marker in BEDROCK_ADAPTIVE_MODEL_MARKERS
    )


# Pi's ``AWS_BEDROCK_FORCE_CACHE=1`` escape hatch for application inference
# profiles whose ARN does not name the Claude model.
BEDROCK_FORCE_CACHE_ENV = "AWS_BEDROCK_FORCE_CACHE"


def bedrock_supports_prompt_caching(
    model_id: str, env: Mapping[str, str] | None = None
) -> bool:
    """Pi's bedrock ``supportsPromptCaching`` (``bedrock-converse-stream.ts:855``).

    Over the lowered id and its ``[\\s_.:]+ -> -`` form: a non-Claude id caches
    only with ``AWS_BEDROCK_FORCE_CACHE=1``; a Claude id caches for the 5.x
    (fable/opus/sonnet), 4.x, 3.7 Sonnet and 3.5 Haiku families.
    """

    lowered = model_id.lower()
    candidates = (lowered, _BEDROCK_ID_SEPARATORS.sub("-", lowered))
    if not any("claude" in candidate for candidate in candidates):
        source = os.environ if env is None else env
        return source.get(BEDROCK_FORCE_CACHE_ENV) == "1"
    markers = (
        "fable-5",
        "opus-5",
        "sonnet-5",
        "-4-",
        "claude-3-7-sonnet",
        "claude-3-5-haiku",
    )
    return any(marker in candidate for candidate in candidates for marker in markers)


def _apply_bedrock_thinking(
    body: dict[str, Any],
    *,
    model_id: str,
    region: str | None,
    reasoning_effort: str | None,
) -> None:
    """Mutate ``body`` with Bedrock Claude's target-specific thinking shape."""

    if reasoning_effort is None:
        return
    display: dict[str, str] = (
        {}
        if _is_gov_cloud_bedrock_target(model_id, region)
        else {"display": ANTHROPIC_THINKING_DISPLAY_DEFAULT}
    )
    if bedrock_supports_adaptive_thinking(model_id):
        body["thinking"] = {"type": "adaptive", **display}
        body["output_config"] = {
            "effort": ANTHROPIC_ADAPTIVE_EFFORT.get(reasoning_effort, reasoning_effort)
        }
    else:
        body["thinking"] = {
            "type": "enabled",
            "budget_tokens": thinking_budget(
                ANTHROPIC_THINKING_BUDGETS.get(
                    reasoning_effort, ANTHROPIC_DEFAULT_THINKING_BUDGET
                ),
                body["max_tokens"],
            ),
            **display,
        }


def _build_bedrock_request_body(
    request: ProviderRequest,
    *,
    anthropic_version: str,
    max_tokens: int,
    context_window: int | None = None,
    timeout_seconds: float | None = None,
    model_id: str,
    region: str | None,
    reasoning_effort: str | None,
    environment: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Build the InvokeModel body, including target-specific thinking shapes.

    Prompt caching follows Pi's Converse cache points
    (``bedrock-converse-stream.ts:886-905``, ``:1106-1118``), expressed as
    Anthropic ``cache_control`` on the preceding block: one after the system
    text and one on the last block of a trailing user message, for Claude
    models that support caching. Long retention always asks for ``ttl: "1h"``;
    tools never carry a cache point.
    """

    retention = resolve_cache_retention(request.cache_retention, environment)
    cache_control = (
        anthropic_cache_control(retention, long_ttl=True)
        if bedrock_supports_prompt_caching(model_id, environment)
        else None
    )
    messages = messages_payload(
        request,
        parse_error_class=BedrockResponseParseError,
        target=ReplayTarget.of(request, BEDROCK_API),
    )
    apply_last_user_cache_breakpoint(messages, cache_control, eligible_types=None)
    body: dict[str, Any] = {
        "anthropic_version": anthropic_version,
        "max_tokens": max_tokens,
    }
    system = system_blocks(request.system_prompt, cache_control)
    if system is not None:
        body["system"] = system
    body["messages"] = messages
    if request.available_tools:
        body["tools"] = [
            serialize_tool_for_anthropic(tool) for tool in request.available_tools
        ]
    body["max_tokens"] = output_limit(
        request,
        body.get("tools", ()),
        max_tokens=max_tokens,
        context_window=context_window,
        timeout_seconds=timeout_seconds,
    )

    _apply_bedrock_thinking(
        body,
        model_id=model_id,
        region=region,
        reasoning_effort=reasoning_effort,
    )
    return body


def bedrock_http_client() -> UrllibJsonHTTPClient:
    """Build the shared JSON client wired with Bedrock InvokeModel error types.

    ``BedrockHTTPStatusError`` keeps its own :meth:`from_http_error` (the Bedrock
    error envelope is a top-level ``message``/``__type`` shape, not the shared
    nested-``error`` shape), so the shared client's status path dispatches to it.
    """

    return UrllibJsonHTTPClient(
        provider_label="Bedrock API",
        status_error_class=BedrockHTTPStatusError,
        transport_error_class=BedrockTransportError,
        parse_error_class=BedrockResponseParseError,
    )


def bedrock_environment(env: Mapping[str, str]) -> dict[str, Any]:
    """Existing adapter defaults, also usable with a detached request env."""
    return {
        "region": env.get("AWS_REGION") or env.get("AWS_DEFAULT_REGION") or "us-east-1",
        "access_key": env.get("AWS_ACCESS_KEY_ID"),
        "secret_key": env.get("AWS_SECRET_ACCESS_KEY"),
        "session_token": env.get("AWS_SESSION_TOKEN"),
    }


@dataclass(frozen=True, slots=True)
class AmazonBedrockProvider:
    """Amazon Bedrock InvokeModel provider behind ProviderPort.

    Targets Claude on Bedrock, which speaks the Anthropic Messages
    request/response shape inside the Bedrock InvokeModel envelope. Auth is
    AWS Signature Version 4 with credentials sourced from environment by
    default.
    """

    model_id: str
    environment: Mapping[str, str] | None = field(
        default=None, kw_only=True, repr=False
    )
    region: str = field(
        default_factory=lambda: bedrock_environment(os.environ)["region"]
    )
    # ``repr=False`` on credential-bearing fields so a stray repr never leaks
    # the AWS signing keys.
    access_key: str | None = field(
        default_factory=lambda: bedrock_environment(os.environ)["access_key"],
        repr=False,
    )
    secret_key: str | None = field(
        default_factory=lambda: bedrock_environment(os.environ)["secret_key"],
        repr=False,
    )
    session_token: str | None = field(
        default_factory=lambda: bedrock_environment(os.environ)["session_token"],
        repr=False,
    )
    http_client: JsonHTTPClient = field(default_factory=bedrock_http_client)
    endpoint_template: str = BEDROCK_ENDPOINT_TEMPLATE
    timeout_seconds: float | None = DEFAULT_IDLE_TIMEOUT_SECONDS
    supports_tool_calls: bool = True
    anthropic_version: str = BEDROCK_ANTHROPIC_VERSION
    max_tokens: int = BEDROCK_DEFAULT_MAX_TOKENS
    context_window: int | None = None
    provider_name: str = "amazon-bedrock"
    # Catalog-resolved request config. AWS SigV4 credentials stay env-resolved
    # (they are not api keys); catalog construction injects only ``extra_headers``
    # (merged into the signed request) and ``reasoning_effort`` (Bedrock Claude
    # speaks the Anthropic body, so thinking is the ``thinking.budget_tokens``
    # shape, mapped via the shared anthropic budgets).
    extra_headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    reasoning_effort: str | None = None
    _clock: Any = None

    @property
    def name(self) -> str:
        return self.provider_name

    def complete(
        self,
        request: ProviderRequest,
        *,
        stream_sink: StreamChunkSink | None = None,
        reasoning_sink: StreamChunkSink | None = None,
        cancel_token: CancelToken | None = None,
    ) -> ProviderResult:
        del stream_sink, reasoning_sink
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        started_at = utc_now()
        if not self.model_id:
            return failed_provider_result(
                request,
                provider_name=self.name,
                started_at=started_at,
                error_type="BedrockConfigurationError",
                error_message=f"--native-model is required for native provider {self.name}.",
            )
        if not self.region:
            return failed_provider_result(
                request,
                provider_name=self.name,
                started_at=started_at,
                error_type="BedrockConfigurationError",
                error_message=f"AWS region is required for native provider {self.name}.",
            )
        if not self.access_key or not self.secret_key:
            return failed_provider_result(
                request,
                provider_name=self.name,
                started_at=started_at,
                error_type="BedrockAuthError",
                error_message=(
                    "AWS signing keys must be set in the environment for native "
                    f"provider {self.name}."
                ),
            )

        url = self.endpoint_template.format(
            region=self.region,
            model_id=urllib.parse.quote(self.model_id, safe=""),
        )
        # Bedrock Claude speaks the Anthropic body (InvokeModel carries the raw
        # Anthropic request), so thinking is placed at the body top level. Pi
        # uses adaptive thinking (``type: adaptive`` + ``output_config.effort``)
        # for the adaptive-capable Claude models (Opus 4.6+, Opus 5.x, Sonnet
        # 4.6/5.x, Fable 5; ``BEDROCK_ADAPTIVE_MODEL_MARKERS``)
        # and the ``budget_tokens`` path otherwise; we mirror that split.
        # ``display`` is forced to "summarized" on both paths (Pi
        # amazon-bedrock.ts:954, :957, :974-978) so the adaptive models — whose
        # API default is "omitted" — still return a thinking summary, except on
        # GovCloud targets, whose Converse schema rejects the field.
        body = _build_bedrock_request_body(
            request,
            anthropic_version=self.anthropic_version,
            max_tokens=self.max_tokens,
            context_window=self.context_window,
            timeout_seconds=self.timeout_seconds,
            model_id=self.model_id,
            region=self.region,
            reasoning_effort=self.reasoning_effort,
            environment=self.environment,
        )

        encoded_body = json.dumps(body).encode("utf-8")
        base_headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        # Merge models.json/model headers into the signed request (so they are
        # covered by the SigV4 signature). Reserved headers that SigV4 owns
        # (``authorization``, ``host``, ``x-amz-*``) are dropped so a custom
        # header can never collide with the signing headers (Pi filters the same
        # set before signing).
        for header_name, header_value in self.extra_headers.items():
            lowered = header_name.lower()
            if lowered in _BEDROCK_RESERVED_HEADERS or lowered.startswith("x-amz-"):
                continue
            base_headers[header_name] = header_value
        base_headers = apply_provider_headers(request, base_headers, target_url=url)
        base_headers = {
            name: value
            for name, value in base_headers.items()
            if name.lower() not in _BEDROCK_RESERVED_HEADERS
            and not name.lower().startswith("x-amz-")
        }
        try:
            signed_headers = _sigv4_sign(
                method="POST",
                url=url,
                headers=base_headers,
                body=encoded_body,
                region=self.region,
                service=BEDROCK_SIGV4_SERVICE,
                access_key=self.access_key,
                secret_key=self.secret_key,
                session_token=self.session_token,
                now=self._utc_now_for_signing(),
            )
        except BedrockProviderError as exc:
            return failed_provider_result(
                request,
                provider_name=self.name,
                started_at=started_at,
                error_type=type(exc).__name__,
                error_message=str(exc),
                metadata=exc.metadata,
            )

        headers: dict[str, str] = {**base_headers, **signed_headers}

        try:
            response = self.http_client.post_json(
                url,
                headers=headers,
                body=body,
                timeout_seconds=self.timeout_seconds,
                cancel_token=cancel_token,
            )
            if response.status_code < 200 or response.status_code >= 300:
                raise BedrockHTTPStatusError(
                    f"Bedrock API request failed with HTTP status {response.status_code}.",
                    metadata={"http_status": response.status_code},
                )
            result = parse_response(
                response.body,
                parse_error_class=BedrockResponseParseError,
                response_label="Bedrock",
                tool_call_provider_prefix="bedrock",
            )
        except BedrockProviderError as exc:
            return failed_provider_result(
                request,
                provider_name=self.name,
                started_at=started_at,
                error_type=type(exc).__name__,
                error_message=str(exc),
                metadata=exc.metadata,
            )

        return ProviderResult(
            status=HarnessStatus.SUCCEEDED,
            provider_name=self.name,
            model_id=self.model_id,
            started_at=started_at,
            ended_at=utc_now(),
            final_text=result.final_text,
            usage=result.usage,
            metadata={
                "stop_reason": result.stop_reason,
                "aws_region": self.region,
            },
            tool_calls=result.tool_calls,
            content_blocks=result.content_blocks,
            api=BEDROCK_API,
        )

    def _utc_now_for_signing(self) -> datetime:
        if self._clock is not None:
            value = self._clock()
            if not isinstance(value, datetime):
                raise BedrockProviderError("clock must return a datetime")
            return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return utc_now()


def _is_gov_cloud_bedrock_target(model_id: str, region: str | None) -> bool:
    """Whether the Bedrock target is GovCloud (Pi: ``isGovCloudBedrockTarget``).

    GovCloud rejects the Claude ``thinking.display`` field, so the adapter omits
    it there. A target is GovCloud when the configured region (lowercased) starts
    with ``us-gov-`` or the model id (lowercased) starts with ``us-gov.`` or
    ``arn:aws-us-gov:`` (amazon-bedrock.ts:933-941).
    """
    if region and region.lower().startswith("us-gov-"):
        return True
    lowered = model_id.lower()
    return lowered.startswith("us-gov.") or lowered.startswith("arn:aws-us-gov:")


class BedrockProviderError(ProviderHTTPError):
    """Base class for sanitized Bedrock provider errors."""


class BedrockHTTPStatusError(BedrockProviderError):
    """Raised when Bedrock returns a non-success HTTP status.

    Bedrock's error envelope is a top-level ``message`` plus ``__type``/``type``
    shape (not the shared nested-``error`` shape ``ProviderHTTPError`` normalizes),
    so this keeps its own :meth:`from_http_error` rather than the class-attribute
    ``api_error_fields`` path.
    """

    @classmethod
    def from_http_error(cls, exc: urllib.error.HTTPError) -> BedrockHTTPStatusError:
        metadata: dict[str, Any] = {"http_status": exc.code}
        try:
            body = decode_json_object(
                exc.read(),
                error_class=BedrockResponseParseError,
                provider_label="Bedrock API",
            )
        except BedrockResponseParseError:
            body = {}
        message = body.get("message")
        if isinstance(message, str):
            metadata["api_error_type"] = sanitize_text(message)
        error_type = body.get("__type") or body.get("type")
        if isinstance(error_type, str):
            metadata.setdefault("api_error_type", sanitize_text(error_type))
        return cls(
            f"Bedrock API request failed with HTTP status {exc.code}.",
            metadata=metadata,
        )


class BedrockTransportError(BedrockProviderError):
    """Raised when the HTTP request cannot reach Bedrock."""


class BedrockResponseParseError(BedrockProviderError):
    """Raised when the Bedrock response shape is unsupported."""


class BedrockAuthError(BedrockProviderError):
    """Raised when AWS credentials are missing or invalid before signing."""


# ---------------------------------------------------------------------------
# AWS Signature Version 4 — pure stdlib implementation.
# ---------------------------------------------------------------------------


def _sigv4_sign(
    method: str,
    url: str,
    headers: Mapping[str, str],
    body: bytes,
    *,
    region: str,
    service: str,
    access_key: str,
    secret_key: str,
    session_token: str | None = None,
    now: datetime | None = None,
) -> dict[str, str]:
    """Compute SigV4 headers for ``method`` ``url`` with ``body``.

    Returns a header dict containing ``Authorization``, ``X-Amz-Date``,
    ``Host``, ``X-Amz-Content-Sha256``, and optionally
    ``X-Amz-Security-Token``. The caller is expected to merge this dict on
    top of the base request headers.

    The algorithm follows the AWS docs' four-step procedure:

    1. Canonical request = METHOD + canonical URI + canonical query +
       canonical headers + signed headers + sha256_hex(body).
    2. String to sign = "AWS4-HMAC-SHA256" + amz_date + credential_scope +
       sha256_hex(canonical_request).
    3. Signing key = HMAC chain over (secret, date, region, service,
       "aws4_request").
    4. Signature = hex(HMAC-SHA256(signing_key, string_to_sign)).
    """

    if not access_key or not secret_key:
        raise BedrockAuthError("AWS signing keys are required for SigV4 signing.")
    if not region:
        raise BedrockAuthError("AWS region is required for SigV4 signing.")
    if not service:
        raise BedrockAuthError("AWS service name is required for SigV4 signing.")

    signing_time = now if now is not None else utc_now()
    if signing_time.tzinfo is None:
        signing_time = signing_time.replace(tzinfo=UTC)
    amz_date = signing_time.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = signing_time.strftime("%Y%m%d")

    parsed = urllib.parse.urlsplit(url)
    if not parsed.hostname:
        raise BedrockAuthError("SigV4 signing requires a URL with a host component.")
    host = parsed.hostname
    if parsed.port is not None and not (
        (parsed.scheme == "https" and parsed.port == 443)
        or (parsed.scheme == "http" and parsed.port == 80)
    ):
        host = f"{host}:{parsed.port}"

    canonical_uri = _canonical_uri(parsed.path)
    canonical_query = _canonical_query(parsed.query)
    payload_hash = hashlib.sha256(body).hexdigest()

    request_headers: dict[str, str] = {}
    for key, value in headers.items():
        request_headers[key.lower()] = _normalize_header_value(value)
    request_headers["host"] = host
    request_headers["x-amz-date"] = amz_date
    request_headers["x-amz-content-sha256"] = payload_hash
    if session_token:
        request_headers["x-amz-security-token"] = session_token

    sorted_header_keys = sorted(request_headers)
    canonical_headers = "".join(
        f"{key}:{request_headers[key]}\n" for key in sorted_header_keys
    )
    signed_headers = ";".join(sorted_header_keys)

    canonical_request = "\n".join(
        [
            method.upper(),
            canonical_uri,
            canonical_query,
            canonical_headers,
            signed_headers,
            payload_hash,
        ]
    )

    credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(
        [
            BEDROCK_SIGV4_ALGORITHM,
            amz_date,
            credential_scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )

    signing_key = _derive_signing_key(secret_key, date_stamp, region, service)
    signature = hmac.new(
        signing_key, string_to_sign.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    authorization = (
        f"{BEDROCK_SIGV4_ALGORITHM} "
        f"Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, "
        f"Signature={signature}"
    )

    result: dict[str, str] = {
        "Authorization": authorization,
        "X-Amz-Date": amz_date,
        "Host": host,
        "X-Amz-Content-Sha256": payload_hash,
    }
    if session_token:
        result["X-Amz-Security-Token"] = session_token
    return result


def _normalize_header_value(value: str) -> str:
    """Trim and collapse runs of whitespace per AWS SigV4 rules."""

    return " ".join(value.split()).strip()


def _canonical_uri(path: str) -> str:
    """Return the SigV4 canonical URI for ``path``.

    AWS spec: URI encode each segment using RFC 3986 unreserved characters
    only, then re-join with `/`. Bedrock's path includes a model id that may
    contain `:` and `.` characters; those must be percent-encoded in the
    canonical URI. We deliberately do *not* double-encode an already-encoded
    URL — the path arriving here is the raw path from `urlsplit`, which is
    expected to be unencoded.
    """

    if not path:
        return "/"
    segments = path.split("/")
    encoded_segments = [
        urllib.parse.quote(segment, safe="-._~") for segment in segments
    ]
    return "/".join(encoded_segments)


def _canonical_query(query: str) -> str:
    """Return the SigV4 canonical query string for ``query``."""

    if not query:
        return ""
    pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
    encoded = [
        (
            urllib.parse.quote(name, safe="-._~"),
            urllib.parse.quote(value, safe="-._~"),
        )
        for name, value in pairs
    ]
    encoded.sort()
    return "&".join(f"{name}={value}" for name, value in encoded)


def _derive_signing_key(
    secret_key: str, date_stamp: str, region: str, service: str
) -> bytes:
    """Derive the SigV4 signing key per the AWS spec.

    ``kSecret`` is `"AWS4" + secret_key`. Each subsequent step HMACs the
    previous key over the date, region, service, and the literal terminator
    `"aws4_request"`.
    """

    k_date = hmac.new(
        ("AWS4" + secret_key).encode("utf-8"),
        date_stamp.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    k_region = hmac.new(k_date, region.encode("utf-8"), hashlib.sha256).digest()
    k_service = hmac.new(k_region, service.encode("utf-8"), hashlib.sha256).digest()
    k_signing = hmac.new(k_service, b"aws4_request", hashlib.sha256).digest()
    return k_signing
