"""Dependency-neutral accumulation of canonical provider usage telemetry."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite

from pipy_harness.native.agent.messages import AgentMessageUsage, AgentUsageCost
from pipy_harness.native.agent.results import AgentUsage

# The key under which a provider adapter's normalized usage reports the
# provider's billed total (``pipy_harness.native.usage.PROVIDER_COST_TOTAL``;
# this layer may not import the adapter helpers).
PROVIDER_COST_TOTAL = "provider_cost_total"
# ``pipy_harness.native.usage.MAX_REPORTED_COST``: 2**53 dollars.
MAX_REPORTED_COST = float(2**53)


@dataclass(frozen=True, slots=True)
class AgentProviderUsageSample:
    """One provider turn's normalized token counters."""

    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    total_tokens: int = 0
    # Pi ``Usage.cacheWrite1h``: the 1h-retention part of ``cache_write_tokens``.
    # Priced at 2x base input; not accumulated as its own counter.
    cache_write_1h_tokens: int = 0
    # Whether the provider reported these counters at all: Pi leaves
    # ``Usage.reasoning``/``cacheWrite1h`` undefined when it did not.
    reports_reasoning: bool = False
    reports_cache_write_1h: bool = False
    # Pi ``Usage.cost.total`` with ``totalFromProvider``: the provider's
    # billed total for the response (OpenRouter), when it reported one.
    provider_cost_total: float | None = None

    def __post_init__(self) -> None:
        reported = self.provider_cost_total
        if reported is not None and _reported_total(reported) is None:
            raise ValueError(
                "AgentProviderUsageSample.provider_cost_total must be finite "
                "and nonnegative"
            )
        for field_name in self.__dataclass_fields__:
            if field_name == "provider_cost_total":
                continue
            value = getattr(self, field_name)
            if field_name.startswith("reports_"):
                if type(value) is not bool:
                    raise TypeError(
                        f"AgentProviderUsageSample.{field_name} must be a bool"
                    )
                continue
            if not isinstance(value, int) or isinstance(value, bool):
                raise TypeError(
                    f"AgentProviderUsageSample.{field_name} must be an integer"
                )

    @classmethod
    def from_mapping(
        cls, usage: Mapping[str, object] | None
    ) -> AgentProviderUsageSample:
        """Normalize provider telemetry using the established coercion rules."""

        if usage is not None and not isinstance(usage, Mapping):
            raise TypeError("usage must be a mapping or None")
        if not usage:
            return cls()
        return cls(
            input_tokens=_coerce_int(usage.get("input_tokens")),
            output_tokens=_coerce_int(usage.get("output_tokens")),
            reasoning_tokens=_coerce_int(usage.get("reasoning_tokens")),
            cache_read_tokens=_coerce_int(usage.get("cached_tokens")),
            cache_write_tokens=_coerce_int(usage.get("cache_write_tokens")),
            total_tokens=_coerce_int(usage.get("total_tokens")),
            cache_write_1h_tokens=_coerce_int(usage.get("cache_write_1h_tokens")),
            reports_reasoning=usage.get("reasoning_tokens") is not None,
            reports_cache_write_1h=usage.get("cache_write_1h_tokens") is not None,
            provider_cost_total=_reported_total(usage.get(PROVIDER_COST_TOTAL)),
        )

    @property
    def effective_total_tokens(self) -> int:
        """Return the explicit positive total or the established fallback."""

        if self.total_tokens > 0:
            return self.total_tokens
        return self.input_tokens + self.output_tokens + self.reasoning_tokens


_PRICING_RATE_FIELDS: tuple[str, ...] = (
    "input_per_million",
    "output_per_million",
    "cache_read_per_million",
    "cache_write_per_million",
)


def _normalize_rates(
    owner: object, type_name: str, field_names: tuple[str, ...]
) -> None:
    for field_name in field_names:
        value = getattr(owner, field_name)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"{type_name}.{field_name} must be numeric")
        if not isfinite(value) or value < 0:
            raise ValueError(f"{type_name}.{field_name} must be finite and nonnegative")
        object.__setattr__(owner, field_name, float(value))


@dataclass(frozen=True, slots=True)
class AgentTokenPricingTier:
    """Pi ``ModelCostTier``: rates for requests whose input exceeds a threshold."""

    input_tokens_above: float
    input_per_million: float
    output_per_million: float
    cache_read_per_million: float = 0.0
    cache_write_per_million: float = 0.0

    def __post_init__(self) -> None:
        _normalize_rates(
            self,
            "AgentTokenPricingTier",
            ("input_tokens_above", *_PRICING_RATE_FIELDS),
        )


@dataclass(frozen=True, slots=True)
class AgentTokenPricing:
    """Per-million-token rates injected by the product composition layer.

    Mirrors Pi ``ModelCost``: four base rates plus optional request-wide
    ``tiers``. Reasoning has no rate of its own; it is part of output.
    """

    input_per_million: float
    output_per_million: float
    cache_read_per_million: float = 0.0
    cache_write_per_million: float = 0.0
    tiers: tuple[AgentTokenPricingTier, ...] = ()

    def __post_init__(self) -> None:
        _normalize_rates(self, "AgentTokenPricing", _PRICING_RATE_FIELDS)
        if not isinstance(self.tiers, tuple) or any(
            type(tier) is not AgentTokenPricingTier for tier in self.tiers
        ):
            raise TypeError(
                "AgentTokenPricing.tiers must be a tuple of AgentTokenPricingTier"
            )

    def rates_for(
        self, prompt_tokens: int
    ) -> AgentTokenPricing | AgentTokenPricingTier:
        """Pi ``calculateCost`` tier choice: the highest threshold exceeded."""

        rates: AgentTokenPricing | AgentTokenPricingTier = self
        matched = -1.0
        for tier in self.tiers:
            if prompt_tokens > tier.input_tokens_above > matched:
                rates = tier
                matched = tier.input_tokens_above
        return rates


@dataclass(frozen=True, slots=True)
class AgentUsageAccumulatorValue:
    """Detached immutable value for every accumulator-owned field."""

    input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    uncached_input_tokens: int
    separate_cache_read_tokens: int
    separate_cache_write_tokens: int
    last_total_tokens: int
    cost_usd: float
    pricing: AgentTokenPricing | None

    def __post_init__(self) -> None:
        for field_name in (
            "input_tokens",
            "output_tokens",
            "reasoning_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "uncached_input_tokens",
            "separate_cache_read_tokens",
            "separate_cache_write_tokens",
            "last_total_tokens",
        ):
            value = getattr(self, field_name)
            if type(value) is not int:
                raise TypeError(f"{field_name} must be an exact integer")
            if value < 0:
                raise ValueError(f"{field_name} must be nonnegative")
        if type(self.cost_usd) is not float:
            raise TypeError("cost_usd must be an exact float")
        if not isfinite(self.cost_usd) or self.cost_usd < 0:
            raise ValueError("cost_usd must be finite and nonnegative")
        if self.pricing is not None and type(self.pricing) is not AgentTokenPricing:
            raise TypeError("pricing must be an exact AgentTokenPricing or None")


@dataclass(frozen=True, slots=True)
class AgentUsageReloadValue:
    """Immutable base for one prepared usage reload path."""


@dataclass(frozen=True, slots=True)
class AgentUsageRefreshValue(AgentUsageReloadValue):
    """Exact detached characterization retained by a refresh no-op."""

    retained: AgentUsageAccumulatorValue

    def __post_init__(self) -> None:
        if type(self.retained) is not AgentUsageAccumulatorValue:
            raise TypeError("retained must be an exact AgentUsageAccumulatorValue")


@dataclass(frozen=True, slots=True)
class AgentUsageFallbackValue(AgentUsageReloadValue):
    """Expected owner identity and detached accumulator installed by fallback."""

    expected_owner_token: object
    replacement: AgentUsageAccumulator

    def __post_init__(self) -> None:
        if type(self.expected_owner_token) is not object:
            raise TypeError("expected_owner_token must be an exact object")
        if type(self.replacement) is not AgentUsageAccumulator:
            raise TypeError("replacement must be an exact AgentUsageAccumulator")


class AgentUsageAccumulator:
    """Accumulate provider usage and project it into canonical agent usage."""

    __slots__ = (
        "input_tokens",
        "output_tokens",
        "reasoning_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "uncached_input_tokens",
        "separate_cache_read_tokens",
        "separate_cache_write_tokens",
        "last_total_tokens",
        "cost_usd",
        "_pricing",
        "_reload_identity",
    )

    def __init__(self, pricing: AgentTokenPricing | None = None) -> None:
        if pricing is not None and not isinstance(pricing, AgentTokenPricing):
            raise TypeError("pricing must be AgentTokenPricing or None")
        self.input_tokens = 0
        self.output_tokens = 0
        self.reasoning_tokens = 0
        self.cache_read_tokens = 0
        self.cache_write_tokens = 0
        self.uncached_input_tokens = 0
        self.separate_cache_read_tokens = 0
        self.separate_cache_write_tokens = 0
        self.last_total_tokens = 0
        self.cost_usd = 0.0
        self._pricing = pricing
        self._reload_identity = object()

    @property
    def pricing(self) -> AgentTokenPricing | None:
        """The rates this accumulator prices with (``None`` prices at zero)."""

        return self._pricing

    @property
    def cache_hit_percent(self) -> float | None:
        """Return cache reads as a percentage of effective input tokens."""

        denominator = float(
            self.input_tokens
            + self.separate_cache_read_tokens
            + self.separate_cache_write_tokens
        )
        if denominator <= 0:
            return None
        return 100.0 * self.cache_read_tokens / denominator

    def absorb(
        self, sample: AgentProviderUsageSample, *, counts_for_context: bool = True
    ) -> None:
        """Accumulate one provider turn without changing its telemetry heuristic.

        ``counts_for_context=False`` (a failed response) still adds the tokens
        and cost but leaves the context value alone.
        """

        if not isinstance(sample, AgentProviderUsageSample):
            raise TypeError("sample must be AgentProviderUsageSample")
        if type(counts_for_context) is not bool:
            raise TypeError("counts_for_context must be a bool")
        input_tokens = sample.input_tokens
        output_tokens = sample.output_tokens
        reasoning_tokens = sample.reasoning_tokens
        cache_read_tokens = sample.cache_read_tokens
        cache_write_tokens = sample.cache_write_tokens
        total_tokens = sample.total_tokens
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.reasoning_tokens += reasoning_tokens
        self.cache_read_tokens += cache_read_tokens
        self.cache_write_tokens += cache_write_tokens
        separate = _cache_counters_are_separate(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_tokens=cache_read_tokens,
            cache_write_tokens=cache_write_tokens,
            total_tokens=total_tokens,
        )
        if separate:
            self.separate_cache_read_tokens += cache_read_tokens
            self.separate_cache_write_tokens += cache_write_tokens
        # Pi ``Usage.input``: prompt tokens not served from or written to cache.
        uncached_input_tokens = (
            input_tokens
            if separate
            else max(0, input_tokens - cache_read_tokens - cache_write_tokens)
        )
        self.uncached_input_tokens += uncached_input_tokens
        # Pi takes context usage from the last assistant message that is not an
        # error and whose usage counts (``getAssistantUsage``:
        # ``calculateContextTokens(usage) > 0``), so a failed or usage-less
        # response keeps the previous value.
        if counts_for_context and sample.effective_total_tokens > 0:
            self.last_total_tokens = sample.effective_total_tokens
        if sample.provider_cost_total is not None:
            # Pi sums ``usage.cost.total``, the billed amount when the
            # provider reported one (``totalFromProvider``), with or without
            # catalog pricing.
            self.cost_usd += sample.provider_cost_total
        elif self._pricing is not None:
            self.cost_usd += _turn_cost(
                self._pricing,
                uncached_input_tokens=uncached_input_tokens,
                output_tokens=output_tokens,
                cache_read_tokens=cache_read_tokens,
                cache_write_tokens=cache_write_tokens,
                cache_write_1h_tokens=sample.cache_write_1h_tokens,
            )

    def agent_usage(self) -> AgentUsage:
        """Return the current counters in the canonical immutable shape."""

        return AgentUsage(
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            reasoning_tokens=self.reasoning_tokens,
            cache_read_tokens=self.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens,
            cost_usd=self.cost_usd,
        )

    def prepare_reload_value_refresh(self) -> AgentUsageRefreshValue:
        """Detach exact usage while making refresh publication an explicit no-op."""

        return AgentUsageRefreshValue(retained=self._reload_value())

    def prepare_reload_value_fallback(
        self, replacement_prototype: AgentUsageAccumulator
    ) -> AgentUsageFallbackValue:
        """Build the authoritative cleared replacement from a cleared prototype.

        Live usage is intentionally irrelevant. Rejecting a pre-warmed prototype
        prevents silently discarding counters while retaining only its pricing.
        """

        if type(replacement_prototype) is not AgentUsageAccumulator:
            raise TypeError(
                "replacement_prototype must be an exact AgentUsageAccumulator"
            )
        replacement_value = replacement_prototype._reload_value()
        if not _usage_value_is_cleared(replacement_value):
            raise ValueError("fallback replacement prototype usage must be cleared")
        return AgentUsageFallbackValue(
            expected_owner_token=self._reload_identity,
            replacement=AgentUsageAccumulator(replacement_value.pricing),
        )

    def reload_value_matches_expected(self, value: AgentUsageReloadValue) -> bool:
        """Check fallback owner identity and the prepared cleared invariant."""

        if type(value) is AgentUsageRefreshValue:
            return True
        if type(value) is AgentUsageFallbackValue:
            if value.expected_owner_token is not self._reload_identity:
                return False
            try:
                return _usage_value_is_cleared(value.replacement._reload_value())
            except (AttributeError, TypeError, ValueError):
                return False
        return False

    def publish_reload_value_refresh(self, value: AgentUsageRefreshValue) -> None:
        """Retain live usage; the accepted value exists for family call symmetry."""

    def _reload_value(self) -> AgentUsageAccumulatorValue:
        return AgentUsageAccumulatorValue(
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            reasoning_tokens=self.reasoning_tokens,
            cache_read_tokens=self.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens,
            uncached_input_tokens=self.uncached_input_tokens,
            separate_cache_read_tokens=self.separate_cache_read_tokens,
            separate_cache_write_tokens=self.separate_cache_write_tokens,
            last_total_tokens=self.last_total_tokens,
            cost_usd=self.cost_usd,
            pricing=self._pricing,
        )


def _usage_value_is_cleared(value: AgentUsageAccumulatorValue) -> bool:
    return (
        value.input_tokens == 0
        and value.output_tokens == 0
        and value.reasoning_tokens == 0
        and value.cache_read_tokens == 0
        and value.cache_write_tokens == 0
        and value.uncached_input_tokens == 0
        and value.separate_cache_read_tokens == 0
        and value.separate_cache_write_tokens == 0
        and value.last_total_tokens == 0
        and value.cost_usd == 0.0
    )


def _coerce_int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return 0


def _cache_counters_are_separate(
    *,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int,
    cache_write_tokens: int,
    total_tokens: int,
) -> bool:
    """Whether the sample reports cache tokens beside, not inside, input.

    Anthropic-style totals count the cache counters once beside input; OpenAI-
    and Gemini-style totals include them in input. Reasoning is part of output
    for every adapter, so it is not added again here.
    """

    if cache_read_tokens <= 0 and cache_write_tokens <= 0:
        return False
    if total_tokens <= 0:
        return False
    minimum_total_if_separate = (
        input_tokens + output_tokens + cache_read_tokens + cache_write_tokens
    )
    return total_tokens >= minimum_total_if_separate


def _turn_cost(
    pricing: AgentTokenPricing,
    *,
    uncached_input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int,
    cache_write_tokens: int,
    cache_write_1h_tokens: int = 0,
) -> float:
    """One turn's total cost with Pi ``calculateCost`` semantics."""

    return turn_cost_parts(
        pricing,
        uncached_input_tokens=uncached_input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read_tokens,
        cache_write_tokens=cache_write_tokens,
        cache_write_1h_tokens=cache_write_1h_tokens,
    ).total


def turn_cost_parts(
    pricing: AgentTokenPricing,
    *,
    uncached_input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int,
    cache_write_tokens: int,
    cache_write_1h_tokens: int = 0,
) -> AgentUsageCost:
    """One turn's cost per token class, Pi ``calculateCost`` (``models.ts``).

    The tier is chosen by the whole prompt (uncached input plus cache reads and
    writes); 1h cache writes cost twice the tier's input rate.
    """

    rates = pricing.rates_for(
        uncached_input_tokens + cache_read_tokens + cache_write_tokens
    )
    long_write = min(cache_write_1h_tokens, cache_write_tokens)
    short_write = cache_write_tokens - long_write
    input_cost = (rates.input_per_million / 1_000_000.0) * uncached_input_tokens
    output_cost = (rates.output_per_million / 1_000_000.0) * output_tokens
    cache_read_cost = (rates.cache_read_per_million / 1_000_000.0) * cache_read_tokens
    cache_write_cost = (
        rates.cache_write_per_million * short_write
        + rates.input_per_million * 2 * long_write
    ) / 1_000_000.0
    return AgentUsageCost(
        input=input_cost,
        output=output_cost,
        cache_read=cache_read_cost,
        cache_write=cache_write_cost,
        total=input_cost + output_cost + cache_read_cost + cache_write_cost,
    )


def _reported_total(value: object) -> float | None:
    """A finite nonnegative billed total up to ``MAX_REPORTED_COST``, else
    ``None`` (no float overflow; the bound keeps every sum finite)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    # An integer is checked exactly before it is rounded to a float.
    if isinstance(value, int) and not 0 <= value <= MAX_REPORTED_COST:
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if isfinite(number) and 0 <= number <= MAX_REPORTED_COST else None


def uncached_input_tokens(sample: AgentProviderUsageSample) -> int:
    """Pi ``Usage.input``: prompt tokens neither read from nor written to cache."""

    if _cache_counters_are_separate(
        input_tokens=sample.input_tokens,
        output_tokens=sample.output_tokens,
        cache_read_tokens=sample.cache_read_tokens,
        cache_write_tokens=sample.cache_write_tokens,
        total_tokens=sample.total_tokens,
    ):
        return sample.input_tokens
    return max(
        0, sample.input_tokens - sample.cache_read_tokens - sample.cache_write_tokens
    )


def message_usage(
    sample: AgentProviderUsageSample, pricing: AgentTokenPricing | None
) -> AgentMessageUsage:
    """Pi ``Usage`` for one response: normalized counters plus its cost.

    ``totalTokens`` is the provider's total when it sent one, else the sum of
    the four counters (what Pi's adapters compute). No pricing prices at zero.
    """

    input_tokens = uncached_input_tokens(sample)
    cost = (
        AgentUsageCost()
        if pricing is None
        else turn_cost_parts(
            pricing,
            uncached_input_tokens=input_tokens,
            output_tokens=sample.output_tokens,
            cache_read_tokens=sample.cache_read_tokens,
            cache_write_tokens=sample.cache_write_tokens,
            cache_write_1h_tokens=sample.cache_write_1h_tokens,
        )
    )
    total_tokens = (
        sample.total_tokens
        if sample.total_tokens > 0
        else input_tokens
        + sample.output_tokens
        + sample.cache_read_tokens
        + sample.cache_write_tokens
    )
    if sample.provider_cost_total is not None:
        # Pi ``applyOpenRouterReportedCost``: the billed total replaces the
        # catalog total; the components stay estimates.
        cost = AgentUsageCost(
            input=cost.input,
            output=cost.output,
            cache_read=cost.cache_read,
            cache_write=cost.cache_write,
            total=sample.provider_cost_total,
            total_from_provider=True,
        )
    return AgentMessageUsage(
        input=input_tokens,
        output=sample.output_tokens,
        cache_read=sample.cache_read_tokens,
        cache_write=sample.cache_write_tokens,
        total_tokens=total_tokens,
        cost=cost,
        reasoning=sample.reasoning_tokens if sample.reports_reasoning else None,
        cache_write_1h=(
            sample.cache_write_1h_tokens if sample.reports_cache_write_1h else None
        ),
    )
