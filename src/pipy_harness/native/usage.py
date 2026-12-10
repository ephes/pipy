"""Privacy-safe provider usage metadata normalization."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, TypeGuard

ProviderUsage = dict[str, int | float]

NORMALIZED_PROVIDER_USAGE_KEYS: tuple[str, ...] = (
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "cached_tokens",
    "cache_write_tokens",
    "reasoning_tokens",
    # Pi ``Usage.cacheWrite1h``: the part of ``cache_write_tokens`` written
    # with 1h retention (Anthropic reports the split).
    "cache_write_1h_tokens",
)


def normalize_provider_usage(value: Mapping[str, Any] | None) -> ProviderUsage:
    """Return only allowlisted provider usage counters.

    Unknown, unavailable, negative, and non-finite counters are omitted rather
    than guessed. Boolean values are rejected because bool is an int subclass
    but not a counter.
    """

    if not value:
        return {}

    usage: ProviderUsage = {}
    for key in NORMALIZED_PROVIDER_USAGE_KEYS:
        item = value.get(key)
        if _is_counter(item):
            usage[key] = item
    return usage


def _is_counter(value: object) -> TypeGuard[int | float]:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return value >= 0
    return isinstance(value, float) and math.isfinite(value) and value >= 0.0


# A provider's billed total for one response (Pi ``Usage.cost`` with
# ``totalFromProvider: true``), carried beside the normalized counters in
# ``ProviderResult.usage``. Never an allowlisted counter: no provider body
# field passes through under this name.
PROVIDER_COST_TOTAL = "provider_cost_total"


def _cost(value: object) -> TypeGuard[int | float]:
    """Pi ``isValidCost``: a finite nonnegative number."""

    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


def openrouter_reported_cost(reported: object) -> float | None:
    """Pi ``applyOpenRouterReportedCost`` (pin ``f9a26365``): the billed
    total of complete, valid OpenRouter usage accounting, else ``None``.

    Without BYOK it is ``cost``; with BYOK ``cost`` plus the upstream
    inference cost (its total, else the sum of its prompt and completion
    parts)."""

    if not isinstance(reported, Mapping) or not _cost(reported.get("cost")):
        return None
    cost = float(reported["cost"])
    byok = reported.get("is_byok")
    if byok is False:
        return cost
    if byok is not True:
        return None
    details = reported.get("cost_details")
    if not isinstance(details, Mapping):
        return None
    upstream = details.get("upstream_inference_cost")
    if upstream is None:
        prompt = details.get("upstream_inference_prompt_cost")
        completions = details.get("upstream_inference_completions_cost")
        if not (_cost(prompt) and _cost(completions)):
            return None
        upstream = prompt + completions
    if not _cost(upstream):
        return None
    return cost + float(upstream)


def with_openrouter_cost(
    usage: Mapping[str, int | float], reported: object
) -> dict[str, int | float]:
    """``usage`` plus OpenRouter's billed total when its accounting is complete."""

    total = openrouter_reported_cost(reported)
    merged = dict(usage)
    if total is not None:
        merged[PROVIDER_COST_TOTAL] = total
    return merged


def is_openrouter(provider_name: str, endpoint: str) -> bool:
    """Pi ``isOpenRouterModel``: the openrouter provider or its endpoint."""

    return provider_name == "openrouter" or "openrouter.ai" in endpoint
