"""DE38a2: the typed model catalog, its public projection and the three
catalog reads of codemode scripts, below the guest.

Pi pi-ai (pin ``f9a26365``) ``src/types.ts`` (``BaseModel``, ``Model``,
``ImageModel``, ``ClassifierModel``), ``src/models.ts``
(``getModelsOfType``, ``getModelOfType``, ``getAvailableOfType``,
``getAllAvailable``) and Pi durable ``src/codemode/models.ts``
(``catalogCall``, ``toModelInfo``). The guest-level and durable cases are
in ``tests/durable/test_durable_codemode_models.py``. See
``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38a2).
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest

from pipy_harness.native.auth_store import AuthStore
from pipy_harness.native.catalog import (
    NativeModelCost,
    NativeModelCostTier,
    NativeModelSpec,
)
from pipy_harness.native.catalog_state import ProviderCatalogState
from pipy_harness.native.catalog_types import (
    MODEL_TYPES,
    ModelCatalogCancelled,
    NativeClassifierModelSpec,
    NativeImageModelSpec,
    TypedModelCatalog,
    model_type_of,
    public_model_info,
)
from pipy_harness.native.codemode.host_globals import (
    CATALOG_GLOBALS,
    MODEL_GLOBALS,
    NO_ARGUMENT,
    DeclaredGlobal,
    GlobalCall,
    check_globals,
)
from pipy_harness.native.durable.codemode_models import catalog_call, catalog_globals

MARK = "SECRET-MARK"


def judge(provider: str = "acme", model_id: str = "judge") -> NativeClassifierModelSpec:
    return NativeClassifierModelSpec(
        provider_name=provider,
        model_id=model_id,
        display_name="Judge",
        api="typesafe-system-one",
        context_window=1000,
        base_url=f"https://{MARK}-url@judge.example/v1?key={MARK}-query",
        headers={"Authorization": f"Bearer {MARK}-auth", "X-Tenant": f"{MARK}-hdr"},
        compat={"token": f"{MARK}-compat"},
    )


def painter(provider: str = "acme", model_id: str = "painter") -> NativeImageModelSpec:
    return NativeImageModelSpec(
        provider_name=provider,
        model_id=model_id,
        display_name="Painter",
        api="openrouter-images",
        base_url=f"https://{MARK}-url@paint.example/v1",
        input=("text", "image"),
        output=("image", "text"),
        cost=NativeModelCost(input=1.5, output=2.0, cache_read=0.25, cache_write=0.0),
        headers={"X-Key": f"{MARK}-hdr"},
    )


def chat(provider: str, model_id: str, **kwargs: Any) -> NativeModelSpec:
    return NativeModelSpec(
        provider, model_id, model_id.title(), "openai-completions", **kwargs
    )


class FakeState:
    """The catalog state the typed catalog reads: rows, provider auth and
    the account filter of chat rows; counts the auth checks."""

    def __init__(
        self,
        rows: list[NativeModelSpec],
        authed: set[str],
        not_in_account: set[str] = frozenset(),  # type: ignore[assignment]
    ) -> None:
        self.rows, self.authed, self.not_in_account = rows, authed, not_in_account
        self.checked: list[str] = []
        self.inside: Any = None

    def get_all(self) -> list[NativeModelSpec]:
        return list(self.rows)

    def provider_configured(self, provider: str) -> bool:
        self.checked.append(provider)
        if self.inside is not None:
            self.inside(provider)
        return provider in self.authed

    def filter_account_models(
        self, rows: list[NativeModelSpec]
    ) -> list[NativeModelSpec]:
        return [row for row in rows if row.model_id not in self.not_in_account]


def catalog(
    authed: set[str] = frozenset({"acme"}),  # type: ignore[assignment]
    not_in_account: set[str] = frozenset(),  # type: ignore[assignment]
) -> tuple[TypedModelCatalog, FakeState]:
    state = FakeState(
        [
            chat("acme", "Acme-One"),
            chat("zeta", "zeta-1"),
            chat("acme", "acme-two"),
            chat("acme", "hidden"),
        ],
        set(authed),
        set(not_in_account),
    )
    value = TypedModelCatalog(
        state,
        image_rows=(painter(), painter("zeta", "brush"), painter("acme", "sketch")),
        classifier_rows=(judge(), judge("zeta", "critic")),
    )
    return value, state


# -- the typed rows ------------------------------------------------------------------


def test_the_three_types_and_their_rows():
    assert MODEL_TYPES == ("chat", "image", "classifier")
    assert model_type_of(chat("acme", "x")) == "chat"
    assert model_type_of(painter()) == "image"
    assert model_type_of(judge()) == "classifier"
    assert painter().reference == "acme/painter"
    assert judge().reference == "acme/judge"


def test_the_builtin_catalog_has_openrouters_classifier_and_image_rows(tmp_path):
    """b2 adds OpenRouter's System One row, b3 its image-generating rows.
    Without OpenRouter auth neither is available."""
    value = TypedModelCatalog(real_state(tmp_path))
    assert [row.reference for row in value.models_of_type("image")] == [
        "openrouter/black-forest-labs/flux.2-pro",
        "openrouter/google/gemini-2.5-flash-image",
        "openrouter/google/gemini-3-pro-image",
        "openrouter/openai/gpt-5-image",
    ]
    assert [row.reference for row in value.models_of_type("classifier")] == [
        "openrouter/~typesafe/jev-latest"
    ]
    assert value.available_of_type("image") == []
    assert value.available_of_type("classifier") == []
    assert value.models_of_type("chat")  # the merged chat catalog


# -- reads -----------------------------------------------------------------------------


def ids(rows: list[Any]) -> list[str]:
    return [row.reference for row in rows]


def test_lists_keep_catalog_order_and_filter_by_exact_provider():
    value, _ = catalog()
    assert ids(value.models_of_type("chat")) == [
        "acme/Acme-One",
        "zeta/zeta-1",
        "acme/acme-two",
        "acme/hidden",
    ]
    assert ids(value.models_of_type("chat", "acme")) == [
        "acme/Acme-One",
        "acme/acme-two",
        "acme/hidden",
    ]
    assert ids(value.models_of_type("image")) == [
        "acme/painter",
        "zeta/brush",
        "acme/sketch",
    ]
    assert ids(value.models_of_type("classifier", "zeta")) == ["zeta/critic"]
    # Exact provider: no case folding (DE38 decision 2), unknown is empty.
    assert value.models_of_type("chat", "ACME") == []
    assert value.models_of_type("image", "nobody") == []


def test_lookup_is_exact_and_typed():
    value, _ = catalog()
    row = value.model_of_type("chat", "acme", "Acme-One")
    assert row is not None and row.reference == "acme/Acme-One"
    assert value.model_of_type("chat", "acme", "acme-one") is None
    assert value.model_of_type("chat", "Acme", "Acme-One") is None
    # Another type's row is not found under this type.
    assert value.model_of_type("image", "acme", "judge") is None
    found = value.model_of_type("classifier", "acme", "judge")
    assert isinstance(found, NativeClassifierModelSpec)
    assert value.model_of_type("image", "acme", "missing") is None


def test_available_means_provider_auth_plus_the_chat_account_filter():
    value, state = catalog(not_in_account={"hidden"})
    assert ids(value.available_of_type("chat")) == ["acme/Acme-One", "acme/acme-two"]
    # Each provider's auth is checked once per read.
    assert state.checked == ["acme", "zeta"]
    # Pi keeps every non-chat row of an authenticated provider.
    assert ids(value.available_of_type("image")) == ["acme/painter", "acme/sketch"]
    assert ids(value.available_of_type("classifier", "zeta")) == []
    state.authed.add("zeta")
    assert ids(value.available_of_type("classifier", "zeta")) == ["zeta/critic"]
    assert value.available_of_type("chat", "Zeta") == []


def test_an_availability_read_stops_when_cancelled():
    value, state = catalog(authed={"acme", "zeta"})
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ModelCatalogCancelled):
        value.available_of_type("chat", cancel=cancel)
    assert state.checked == []
    # Cancelled during the first provider's check: no further check.
    cancel = threading.Event()
    state.inside = lambda provider: cancel.set()
    with pytest.raises(ModelCatalogCancelled):
        value.available_of_type("image", cancel=cancel)
    assert state.checked == ["acme"]
    # Cancelled during the account filter (review round 2): no answer.
    cancel = threading.Event()
    state.inside = None
    real_filter = state.filter_account_models

    def filtering(rows: list[NativeModelSpec]) -> list[NativeModelSpec]:
        cancel.set()
        return real_filter(rows)

    state.filter_account_models = filtering  # type: ignore[method-assign]
    with pytest.raises(ModelCatalogCancelled):
        value.available_of_type("chat", cancel=cancel)


# -- the public projection ---------------------------------------------------------------


def test_the_public_projection_of_each_type():
    row = chat(
        "acme",
        "Acme-One",
        reasoning=True,
        thinking_level_map={"high": "max", "off": None},
        input=("text", "image"),
        cost=NativeModelCost(
            input=3.0,
            output=15.0,
            cache_read=0.3,
            cache_write=3.75,
            tiers=(NativeModelCostTier(200_000, input=6.0, output=22.5),),
        ),
        context_window=200_000,
        max_tokens=64_000,
        base_url=f"https://{MARK}@x.example",
        headers={"X-Api-Key": MARK},
        compat={"secret": MARK},
    )
    assert public_model_info(row) == {
        "id": "Acme-One",
        "name": "Acme-One",
        "api": "openai-completions",
        "provider": "acme",
        "type": "chat",
        "input": ["text", "image"],
        "cost": {
            "input": 3.0,
            "output": 15.0,
            "cacheRead": 0.3,
            "cacheWrite": 3.75,
            "tiers": [
                {
                    "inputTokensAbove": 200_000,
                    "input": 6.0,
                    "output": 22.5,
                    "cacheRead": 0.0,
                    "cacheWrite": 0.0,
                }
            ],
        },
        "reasoning": True,
        "thinkingLevelMap": {"high": "max", "off": None},
        "contextWindow": 200_000,
        "maxTokens": 64_000,
    }
    # No tiers and no thinking map: the keys are left out, as Pi's optional ones.
    plain = public_model_info(chat("acme", "acme-two"))
    assert "tiers" not in plain["cost"] and "thinkingLevelMap" not in plain
    assert public_model_info(painter()) == {
        "id": "painter",
        "name": "Painter",
        "api": "openrouter-images",
        "provider": "acme",
        "type": "image",
        "input": ["text", "image"],
        "cost": {"input": 1.5, "output": 2.0, "cacheRead": 0.25, "cacheWrite": 0.0},
        "output": ["image", "text"],
    }
    assert public_model_info(judge()) == {
        "id": "judge",
        "name": "Judge",
        "api": "typesafe-system-one",
        "provider": "acme",
        "type": "classifier",
        "input": ["text"],
        "cost": {"input": 0.0, "output": 0.0, "cacheRead": 0.0, "cacheWrite": 0.0},
        "contextWindow": 1000,
    }


def test_the_projection_is_detached_json_without_transport_or_credentials():
    rows = [
        chat("acme", "x", base_url=MARK, headers={"A": MARK}, compat={"k": MARK}),
        painter(),
        judge(),
    ]
    for row in rows:
        info = public_model_info(row)
        text = json.dumps(info)
        assert MARK not in text
        assert not {"baseUrl", "headers", "compat"} & info.keys()
        # A new value each time: changing one changes nothing else.
        info["input"].append("video")
        assert public_model_info(row)["input"] != info["input"]


# -- the catalog globals' calls ----------------------------------------------------------


def run(name: str, *args: Any, value: TypedModelCatalog | None = None) -> Any:
    return catalog_call(name, list(args), value or catalog()[0], threading.Event())


def test_the_three_reads_answer_public_rows():
    assert [m["id"] for m in run("models.get_models_of_type", "chat", "acme")] == [
        "Acme-One",
        "acme-two",
        "hidden",
    ]
    assert [m["id"] for m in run("models.get_models_of_type", "image", None)] == [
        "painter",
        "brush",
        "sketch",
    ]
    assert [m["id"] for m in run("models.get_available_of_type", "classifier")] == [
        "judge"
    ]
    assert run("models.get_model_of_type", "classifier", "acme", "judge") == (
        public_model_info(judge())
    )
    assert run("models.get_model_of_type", "classifier", "acme", "Judge") is None
    assert run("models.get_models_of_type", "classifier", "nobody") == []


@pytest.mark.parametrize(
    ("name", "args", "message"),
    [
        (
            "models.get_models_of_type",
            ["video"],
            'Unknown model type "video". Use "chat", "image", or "classifier".',
        ),
        (
            "models.get_models_of_type",
            [],
            'Unknown model type None. Use "chat", "image", or "classifier".',
        ),
        (
            "models.get_available_of_type",
            [3],
            'Unknown model type an int. Use "chat", "image", or "classifier".',
        ),
        ("models.get_models_of_type", ["chat", 3], "provider must be a string"),
        (
            "models.get_available_of_type",
            ["chat", ["acme"]],
            "provider must be a string",
        ),
        (
            "models.get_model_of_type",
            ["chat", "acme/Acme-One"],
            "models.get_model_of_type(type, provider, id) expects three strings, "
            "got (a string, a string). The provider and the id are separate "
            'arguments, for example models.get_model_of_type("classifier", '
            '"typesafe", "jev-latest").',
        ),
        (
            "models.get_model_of_type",
            ["chat", None, {"id": 1, "provider": 2}],
            "models.get_model_of_type(type, provider, id) expects three strings, "
            "got (a string, None, { id, provider }). The provider and the id are "
            "separate arguments, for example models.get_model_of_type("
            '"classifier", "typesafe", "jev-latest").',
        ),
        (
            "models.get_model_of_type",
            ["sound", "acme", "x"],
            'Unknown model type "sound". Use "chat", "image", or "classifier".',
        ),
    ],
    ids=[
        "unknown-type",
        "absent-type",
        "int-type",
        "int-provider",
        "list-provider",
        "two-arguments",
        "null-provider",
        "lookup-type",
    ],
)
def test_invalid_arguments_raise_actionable_errors(name, args, message):
    value, state = catalog()
    with pytest.raises(ValueError) as raised:
        run(name, *args, value=value)
    assert str(raised.value) == message
    assert state.checked == []


def test_the_catalog_globals_are_the_models_namespace_and_spread():
    value, _ = catalog()
    declared = catalog_globals(value)
    assert [g.name for g in declared] == list(CATALOG_GLOBALS)
    assert CATALOG_GLOBALS == (
        "models.get_models_of_type",
        "models.get_available_of_type",
        "models.get_model_of_type",
    )
    # DE38b5: the two paid calls follow the reads, as Pi's ``MODEL_CALLS``.
    assert MODEL_GLOBALS == (
        *CATALOG_GLOBALS,
        "models.classify",
        "models.generate_images",
    )
    assert all(g.spread for g in declared)
    # The executor reads the catalog as it is at the call.
    cancel = threading.Event()
    lookup = declared[2]
    assert lookup.execute(["image", "acme", "sketch"], GlobalCall(cancel))["id"] == (
        "sketch"
    )
    cancel.set()
    with pytest.raises(ModelCatalogCancelled):
        declared[1].execute(["chat"], GlobalCall(cancel))
    assert NO_ARGUMENT is not None


def test_only_the_tool_may_declare_the_models_namespace():
    with pytest.raises(
        ValueError, match='Invalid global name "models.get_models_of_type"'
    ):
        check_globals([DeclaredGlobal("models.get_models_of_type", True)])
    check_globals([DeclaredGlobal(name, True) for name in MODEL_GLOBALS], builtin=True)
    for name in ("models", "models.list", "models.generateImages"):
        with pytest.raises(ValueError, match="Invalid global name"):
            check_globals([DeclaredGlobal(name, True)], builtin=True)


# -- over the real catalog state ---------------------------------------------------------


def real_state(root: Path, env: dict[str, str] | None = None) -> ProviderCatalogState:
    (root / "models.json").write_text(
        json.dumps(
            {
                "providers": {
                    "acme": {
                        "baseUrl": f"https://{MARK}-url@acme.example/v1?key={MARK}-q",
                        "apiKey": f"{MARK}-key",
                        "api": "openai-completions",
                        "headers": {"X-Tenant": f"{MARK}-ph"},
                        "models": [
                            {
                                "id": "Acme-One",
                                "headers": {"X-Model": f"{MARK}-mh"},
                                "reasoning": True,
                            },
                            {"id": "acme-two"},
                        ],
                    },
                }
            }
        )
    )
    return ProviderCatalogState(
        models_json_path=root / "models.json",
        auth_store=AuthStore(path=root / "auth.json"),
        env=env or {},
        openai_codex_auth_path=root / "codex.json",
    )


@pytest.mark.parametrize("owner", ["anthropic", None])
def test_a_runtime_api_key_makes_only_its_own_provider_available(tmp_path, owner):
    """Review round 1: Pi gives ``--api-key`` to the starting model's
    provider alone; it is no auth for any other provider, and for none
    before the starting model is known."""
    state = real_state(tmp_path)
    state.runtime_api_key = f"{MARK}-runtime"
    state.runtime_api_key_provider = owner
    value = TypedModelCatalog(state)
    assert run("models.get_available_of_type", "chat", "xai", value=value) == []
    anthropic = run("models.get_available_of_type", "chat", "anthropic", value=value)
    assert bool(anthropic) is (owner == "anthropic")
    # The CLI's own availability keeps its rule (not this slice's).
    assert state.provider_available("xai")


def test_one_auth_check_per_provider_on_the_real_state(tmp_path):
    """Review round 1: the account filter does not check auth again for
    each chat row."""
    state = real_state(tmp_path)
    checks: list[str] = []
    real = state._provider_available

    def counted(provider: str, **kwargs: Any) -> bool:
        checks.append(provider)
        return real(provider, **kwargs)

    state._provider_available = counted  # type: ignore[method-assign]
    (tmp_path / "auth.json").write_text(
        json.dumps({"xai": {"type": "api_key", "key": f"{MARK}-stored"}})
    )
    state.refresh()
    rows = TypedModelCatalog(state).available_of_type("chat", "xai")
    assert len(rows) > 1
    assert checks == ["xai"]


def test_the_typed_catalog_reads_the_merged_catalog_and_auth(tmp_path):
    state = real_state(tmp_path)
    value = TypedModelCatalog(state)
    acme = [
        m["id"] for m in run("models.get_models_of_type", "chat", "acme", value=value)
    ]
    assert acme == ["Acme-One", "acme-two"]
    available = run("models.get_available_of_type", "chat", value=value)
    assert {m["provider"] for m in available} == {"fake", "acme"}
    assert [m["id"] for m in available if m["provider"] == "acme"] == acme
    # A built-in provider without auth until a key is stored.
    xai = [
        m["id"] for m in run("models.get_models_of_type", "chat", "xai", value=value)
    ]
    assert xai
    assert run("models.get_available_of_type", "chat", "xai", value=value) == []
    (tmp_path / "auth.json").write_text(
        json.dumps({"xai": {"type": "api_key", "key": f"{MARK}-stored"}})
    )
    state.refresh()
    available = run("models.get_available_of_type", "chat", "xai", value=value)
    assert [m["id"] for m in available] == xai
    everything = json.dumps(
        [
            run("models.get_models_of_type", "chat", value=value),
            run("models.get_available_of_type", "chat", value=value),
            run("models.get_model_of_type", "chat", "acme", "Acme-One", value=value),
        ]
    )
    assert MARK not in everything
