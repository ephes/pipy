"""DE45c-R2: provider-reported cost totals, ``Usage.cost.totalFromProvider`` (P19, U61).

pi-ai 1.5.0 (pin ``f9a26365``) prices every response from the catalog
(``calculateCost``, ``totalFromProvider: false``) and, for OpenRouter,
replaces ``cost.total`` with OpenRouter's billed amount and marks it
``totalFromProvider: true`` (``utils/openrouter-cost.ts``; the case table
below copies ``openrouter-cost.test.ts``). Component costs stay catalog
estimates. Pi durable stores the usage on the answer and copies it into
``pi.usage`` at a key's first record; ``addUsage`` sums the totals and
leaves the flag as the first record set it (``harness/usage.ts``). Native
writes the flag only when it is true (absent and ``false`` both mean an
estimate in pi-ai), in canonical codec version 5, Pi's session JSON and
``pi.usage``; Memory, SQLite and reopened SQLite are compared.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
from generation_support import Wire, admit, completion, definition
from test_generation import entries

from pipy_harness.native.agent import usage as agent_usage
from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentMessageUsage,
    AgentUsageCost,
)
from pipy_harness.native.agent.request import snapshot_provider_request
from pipy_harness.native.agent.usage import (
    AgentProviderUsageSample,
    AgentTokenPricing,
    AgentUsageAccumulator,
    message_usage,
)
from pipy_harness.native.agent.usage_json import usage_from_json, usage_to_json
from pipy_harness.native.catalog import NativeModelSpec
from pipy_harness.native.durable.canonical_codec import (
    CanonicalCodecError,
    decode_canonical,
    encode_canonical,
)
from pipy_harness.native.durable.generation import USAGE_DOC
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.session_core import Session
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.usage_ledger import add_usage, usage_tree
from pipy_harness.native.http import JsonResponse
from pipy_harness.native.models import ProviderRequest
from pipy_harness.native.usage import PROVIDER_COST_TOTAL, openrouter_reported_cost

OPENROUTER = NativeModelSpec("openrouter", "vendor/model", "Test", "openai-completions")


@pytest.mark.parametrize(
    ("reported", "total"),
    [
        (
            {
                "cost": 0,
                "is_byok": False,
                "cost_details": {
                    "upstream_inference_cost": 0,
                    "upstream_inference_prompt_cost": 0,
                    "upstream_inference_completions_cost": 0,
                },
            },
            0.0,
        ),
        (
            {
                "cost": 0.1,
                "is_byok": True,
                "cost_details": {
                    "upstream_inference_cost": 0.9,
                    "upstream_inference_prompt_cost": 0.6,
                    "upstream_inference_completions_cost": 0.3,
                },
            },
            1.0,
        ),
        (
            {
                "cost": 0.1,
                "is_byok": True,
                "cost_details": {
                    "upstream_inference_cost": None,
                    "upstream_inference_prompt_cost": 0.6,
                    "upstream_inference_completions_cost": 0.3,
                },
            },
            pytest.approx(1.0),
        ),
        ({"cost": None, "is_byok": False, "cost_details": None}, None),
        ({"cost": 0.1, "is_byok": True, "cost_details": None}, None),
        ({"cost": 0.1}, None),
        ({"cost": True, "is_byok": False}, None),
        ({"cost": -1, "is_byok": False}, None),
        (None, None),
        # Only an explicit null upstream total sums the parts (review 1).
        (
            {
                "cost": 0.1,
                "is_byok": True,
                "cost_details": {
                    "upstream_inference_prompt_cost": 0.6,
                    "upstream_inference_completions_cost": 0.3,
                },
            },
            None,
        ),
        # Beyond the float range is not finite; a sum that overflows neither.
        ({"cost": 10**400, "is_byok": False}, None),
        (
            {
                "cost": 1e308,
                "is_byok": True,
                "cost_details": {"upstream_inference_cost": 1e308},
            },
            None,
        ),
    ],
)
def test_openrouter_accounting_matches_the_pinned_cases(reported, total):
    assert openrouter_reported_cost(reported) == total


def test_a_reported_total_replaces_only_the_catalog_total():
    pricing = AgentTokenPricing(1, 2, 3, 4)
    raw = {"input_tokens": 20, "output_tokens": 10, "total_tokens": 30}
    estimate = message_usage(AgentProviderUsageSample.from_mapping(raw), pricing)
    billed = message_usage(
        AgentProviderUsageSample.from_mapping({**raw, PROVIDER_COST_TOTAL: 0.5}),
        pricing,
    )
    assert estimate.cost.total_from_provider is False
    assert billed.cost.total == 0.5 and billed.cost.total_from_provider is True
    # The adapter key and the key the agent layer reads are one.
    assert PROVIDER_COST_TOTAL == agent_usage.PROVIDER_COST_TOTAL
    assert (billed.cost.input, billed.cost.output) == (
        estimate.cost.input,
        estimate.cost.output,
    )


def flagged(total: float = 0.5) -> AgentMessageUsage:
    return AgentMessageUsage(
        input=1,
        output=1,
        total_tokens=2,
        cost=AgentUsageCost(0.25, 0.75, 0, 0, total, total_from_provider=True),
    )


def test_session_json_writes_the_flag_only_when_reported():
    body = usage_to_json(flagged())
    assert body["cost"]["totalFromProvider"] is True
    assert usage_from_json(body) == flagged()
    estimate = usage_to_json(AgentMessageUsage())
    assert "totalFromProvider" not in estimate["cost"]
    # pi-ai writes ``false`` for a catalog estimate; both read as one.
    estimate["cost"]["totalFromProvider"] = False
    assert usage_from_json(estimate) == AgentMessageUsage()
    estimate["cost"]["totalFromProvider"] = "yes"
    with pytest.raises(ValueError):
        usage_from_json(estimate)


def test_canonical_version_5_carries_the_flag_and_estimates_keep_older_bytes():
    def answer(usage: AgentMessageUsage) -> AgentAssistantMessage:
        return AgentAssistantMessage(ProductContent("a"), usage=usage)

    billed = encode_canonical(answer(flagged()))
    assert billed["codec_version"] == 5
    assert decode_canonical(billed) == answer(flagged())
    assert decode_canonical(billed).usage.cost.total_from_provider is True
    assert encode_canonical(answer(AgentMessageUsage()))["codec_version"] == 1
    with pytest.raises(CanonicalCodecError):
        encode_canonical(answer(flagged()), codec_version=4)
    # Version 5 stores the flag only when true: a stored false is refused.
    stored_false = copy.deepcopy(billed)
    [cost] = [n for n in stored_false["nodes"] if n["tag"] == "AgentUsageCost"]
    flag = cost["children"][cost["keys"].index("total_from_provider")]
    assert stored_false["nodes"][flag] == {"tag": "scalar", "value": True}
    stored_false["nodes"][flag]["value"] = False
    with pytest.raises(CanonicalCodecError):
        decode_canonical(stored_false)


def test_pi_usage_keeps_the_flag_of_a_keys_first_record():
    """Pi ``recordUsage``: the first record is copied, ``addUsage`` sums
    the totals and never touches ``totalFromProvider``."""
    billed = usage_tree(flagged(0.5))
    estimate = usage_tree(AgentMessageUsage(cost=AgentUsageCost(total=0.25)))
    assert billed["cost"]["totalFromProvider"] is True
    assert "totalFromProvider" not in estimate["cost"]
    first: Any = {"models": {}}
    add_usage(first, "m", copy.deepcopy(billed))
    add_usage(first, "m", copy.deepcopy(estimate))
    assert first["models"]["m"]["cost"]["total"] == 0.75
    assert first["models"]["m"]["cost"]["totalFromProvider"] is True
    later: Any = {"models": {}}
    add_usage(later, "m", copy.deepcopy(estimate))
    add_usage(later, "m", copy.deepcopy(billed))
    assert later["models"]["m"]["cost"]["total"] == 0.75
    assert "totalFromProvider" not in later["models"]["m"]["cost"]


class Billed(Wire):
    """OpenRouter's Chat Completions answer with its usage accounting."""

    def post_json(self, url: str, **kwargs: Any) -> JsonResponse:
        response = super().post_json(url, **kwargs)
        body = copy.deepcopy(response.body)
        body["usage"].update({"cost": 0.0123, "is_byok": False})
        return JsonResponse(200, body)


def seed(tmp_path: Path) -> Any:
    return snapshot_provider_request(
        ProviderRequest("system", "input", "openrouter", "vendor/model", tmp_path)
    )


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_a_durable_answer_stores_the_billed_total(tmp_path, monkeypatch, backend):
    for name in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    path = tmp_path / "session.sqlite"
    store = (
        MemoryStorage()
        if backend == "memory"
        else open_sqlite_storage(str(path), mode="create")
    )
    session = Session(store)
    wire = Billed()
    task = definition(
        tmp_path, wire, spec=OPENROUTER, pricing=AgentTokenPricing(1, 2, 3, 4)
    )
    conversation, _, task_id = admit(session, task, seed(tmp_path))
    done, _ = completion(session, task_id)
    scheduler = TaskScheduler(session, [task])
    scheduler.open()
    scheduler.resume()
    assert done.wait(10)

    def observed(owner: Session) -> tuple[Any, Any]:
        [entry] = [
            e
            for e in entries(owner, conversation)
            if e.to_tree()["kind"] == "pi.assistant"
        ]
        answer: Any = decode_canonical(entry.to_tree()["model"][0])
        snapshot = owner.snapshot(USAGE_DOC, conversation_id=conversation)
        assert snapshot is not None
        ledger: Any = snapshot.value.thaw()
        return answer.usage.cost, ledger["models"]["openrouter/vendor/model"]["cost"]

    cost, ledger = observed(session)
    assert cost.total == 0.0123 and cost.total_from_provider is True
    assert cost.input == pytest.approx(16 / 1e6)
    assert ledger["total"] == 0.0123 and ledger["totalFromProvider"] is True
    session.close(timeout=10)
    if backend == "sqlite":
        reopened = Session(open_sqlite_storage(str(path), mode="open"))
        try:
            assert observed(reopened) == (cost, ledger)
        finally:
            reopened.close(timeout=10)


def test_a_non_finite_cost_is_not_a_reported_total():
    assert openrouter_reported_cost({"cost": float("inf"), "is_byok": False}) is None


def test_a_huge_reported_total_is_ignored_not_raised():
    raw = {"input_tokens": 1, "output_tokens": 1, PROVIDER_COST_TOTAL: 10**400}
    assert AgentProviderUsageSample.from_mapping(raw).provider_cost_total is None
    with pytest.raises(ValueError):
        AgentProviderUsageSample(provider_cost_total=10**400)


@pytest.mark.parametrize("pricing", [None, AgentTokenPricing(1, 2, 3, 4)])
def test_the_ordinary_run_total_adds_the_billed_amount(pricing):
    """Pi sums ``usage.cost.total``: the billed total when reported, also
    without catalog pricing."""
    accumulator = AgentUsageAccumulator(pricing)
    raw = {"input_tokens": 20, "output_tokens": 10, "total_tokens": 30}
    accumulator.absorb(
        AgentProviderUsageSample.from_mapping({**raw, PROVIDER_COST_TOTAL: 0.5})
    )
    assert accumulator.agent_usage().cost_usd == 0.5


def test_reported_totals_stay_bounded_so_every_sum_is_finite():
    """Totals above 2**53 dollars are not kept: the run total and
    ``pi.usage`` add reported totals and must stay finite (review 2)."""
    assert openrouter_reported_cost({"cost": 1e16, "is_byok": False}) is None
    assert openrouter_reported_cost({"cost": 2.0**53, "is_byok": False}) == 2.0**53
    # An integer just above the bound is not rounded down into it (review 3).
    assert openrouter_reported_cost({"cost": 2**53 + 1, "is_byok": False}) is None
    raw = {"input_tokens": 1, PROVIDER_COST_TOTAL: 2**53 + 1}
    assert AgentProviderUsageSample.from_mapping(raw).provider_cost_total is None
    accumulator = AgentUsageAccumulator()
    for _ in range(2):
        accumulator.absorb(
            AgentProviderUsageSample.from_mapping(
                {"input_tokens": 1, PROVIDER_COST_TOTAL: 2.0**53}
            )
        )
    assert accumulator.agent_usage().cost_usd == 2.0**54
    with pytest.raises(ValueError):
        AgentProviderUsageSample(provider_cost_total=1e308)


def test_the_codec_refuses_a_flag_that_is_not_a_bool():
    cost = AgentUsageCost(total=1)
    object.__setattr__(cost, "total_from_provider", 1)
    with pytest.raises(CanonicalCodecError):
        encode_canonical(cost)
