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
# The largest billed amount kept (2**53 dollars). Pi has no bound; a larger
# one is not real accounting, and the bound keeps every sum of reported
# totals (the run total, ``pi.usage``) finite.
MAX_REPORTED_COST = float(2**53)


def _cost(value: object) -> float | None:
    """Pi ``isValidCost``: a finite nonnegative number, as a float. A JSON
    number beyond the float range is not finite (JavaScript reads it as
    ``Infinity``)."""

    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    # An integer is checked exactly before it is rounded to a float.
    if isinstance(value, int) and not 0 <= value <= MAX_REPORTED_COST:
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return (
        number if math.isfinite(number) and 0 <= number <= MAX_REPORTED_COST else None
    )


def openrouter_reported_cost(reported: object) -> float | None:
    """Pi ``applyOpenRouterReportedCost`` (pin ``f9a26365``): the billed
    total of complete, valid OpenRouter usage accounting, else ``None``.

    Without BYOK it is ``cost``; with BYOK ``cost`` plus the upstream
    inference cost: its total, or, only when that total is an explicit
    ``null``, the sum of its prompt and completion parts. A total that is
    not finite is not stored (Pi would keep ``Infinity``, which JSON cannot
    hold), so the catalog estimate stays."""

    if not isinstance(reported, Mapping):
        return None
    cost = _cost(reported.get("cost"))
    if cost is None:
        return None
    byok = reported.get("is_byok")
    if byok is False:
        return cost
    if byok is not True:
        return None
    details = reported.get("cost_details")
    if not isinstance(details, Mapping):
        return None
    if "upstream_inference_cost" in details and (
        details["upstream_inference_cost"] is None
    ):
        prompt = _cost(details.get("upstream_inference_prompt_cost"))
        completions = _cost(details.get("upstream_inference_completions_cost"))
        if prompt is None or completions is None:
            return None
        upstream = _cost(prompt + completions)
    else:
        upstream = _cost(details.get("upstream_inference_cost"))
    if upstream is None:
        return None
    return _cost(cost + upstream)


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
