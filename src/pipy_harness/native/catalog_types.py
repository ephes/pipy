"""The typed model catalog: chat, image and classifier rows (DE38a2).

Pi pi-ai (pin ``f9a26365``) ``src/types.ts`` (``BaseModel``, ``Model``,
``ImageModel``, ``ClassifierModel``, ``ModelType``), ``src/models.ts``
(``getModelsOfType``, ``getModelOfType``, ``getAvailableOfType``,
``getAllAvailable``) and ``src/utils/model-operations.ts``
(``isModelType``):

- A row has one **type**. Chat rows are the merged catalog's
  :class:`~pipy_harness.native.catalog.NativeModelSpec` rows
  (``catalog_state.ProviderCatalogState``); image-generation and classifier
  rows are their own types (:class:`NativeImageModelSpec`,
  :class:`NativeClassifierModelSpec`). A chat row that accepts images is
  still a chat row. The built-in classifier table holds OpenRouter's
  System One row (DE38b2), the image table OpenRouter's image-generating
  rows (DE38b3).
- **Reads** keep catalog order. A provider filter and a lookup match the
  provider and the id exactly (DE38 decision 2; the CLI's lookup folds
  case). *Available* means the provider has configured auth (a runtime
  ``--api-key`` counts only for its own provider, as Pi's runtime key),
  and for a chat row also the account filter (Pi ``filterModels``:
  Copilot's model list); a non-chat row of an authenticated provider is
  available, as in Pi's ``getAllAvailable`` without ``filterAllModels``.
  An availability read checks each provider's auth once and stops with
  :class:`ModelCatalogCancelled` once its ``cancel`` is set.
- The **public projection** (:func:`public_model_info`) is an explicit
  serializer per type: identity, name, API, type, modalities, public
  costs, limits and chat capabilities. It never carries the base URL,
  headers, compatibility data or anything of the auth state (DE38
  decision 3; Pi drops only ``headers``).

See ``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38a2).
"""

from __future__ import annotations

import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Final, Literal, Protocol

from pipy_harness.native.catalog import NativeModelCost, NativeModelSpec

ModelType = Literal["chat", "image", "classifier"]
MODEL_TYPES: Final[tuple[ModelType, ...]] = ("chat", "image", "classifier")


@dataclass(frozen=True, slots=True)
class NativeImageModelSpec:
    """An image-generation row (Pi ``ImageModel``): usable only to
    generate images. ``output`` always holds ``"image"``; ``"text"`` means
    the model can also return text."""

    provider_name: str
    model_id: str
    display_name: str
    api: str
    base_url: str | None = None
    input: tuple[str, ...] = ("text",)
    output: tuple[str, ...] = ("image",)
    cost: NativeModelCost = field(default_factory=NativeModelCost)
    headers: Mapping[str, str] | None = None

    @property
    def reference(self) -> str:
        return f"{self.provider_name}/{self.model_id}"


@dataclass(frozen=True, slots=True)
class NativeClassifierModelSpec:
    """A structured classifier row (Pi ``ClassifierModel``): usable only
    to classify."""

    provider_name: str
    model_id: str
    display_name: str
    api: str
    context_window: int
    base_url: str | None = None
    input: tuple[str, ...] = ("text",)
    cost: NativeModelCost = field(default_factory=NativeModelCost)
    headers: Mapping[str, str] | None = None
    compat: Any | None = None

    @property
    def reference(self) -> str:
        return f"{self.provider_name}/{self.model_id}"


AnyModelSpec = NativeModelSpec | NativeImageModelSpec | NativeClassifierModelSpec


def _openrouter_image(
    model_id: str,
    name: str,
    input: tuple[str, ...],
    output: tuple[str, ...],
    cost: tuple[float, float, float, float],
) -> NativeImageModelSpec:
    return NativeImageModelSpec(
        provider_name="openrouter",
        model_id=model_id,
        display_name=name,
        api="openrouter-images",
        base_url="https://openrouter.ai/api/v1",
        input=input,
        output=output,
        cost=NativeModelCost(
            input=cost[0], output=cost[1], cache_read=cost[2], cache_write=cost[3]
        ),
    )


# The built-in image rows (DE38b3): OpenRouter's image-generating models on
# its chat completions endpoint with image output (Pi
# ``catalog/sources/openrouter.ts``: type image, api ``openrouter-images``,
# base URL ``https://openrouter.ai/api/v1``, input and output modalities
# from the ``output_modalities=image`` listing). Hand-authored like
# ``catalog_data``'s chat rows and deliberately smaller than Pi's generated
# table, in its order: the image-only FLUX.2 Pro and three models that also
# return text, with values from Pi's generated OpenRouter catalog. A chat
# row that only accepts images stays a chat row.
BUILTIN_IMAGE_MODEL_ROWS: Final[tuple[NativeImageModelSpec, ...]] = (
    _openrouter_image(
        "black-forest-labs/flux.2-pro",
        "Black Forest Labs: FLUX.2 Pro",
        ("text", "image"),
        ("image",),
        (0.0, 0.0, 0.0, 0.0),
    ),
    _openrouter_image(
        "google/gemini-2.5-flash-image",
        "Google: Nano Banana (Gemini 2.5 Flash Image)",
        ("image", "text"),
        ("image", "text"),
        (0.3, 2.5, 0.03, 0.083333),
    ),
    _openrouter_image(
        "google/gemini-3-pro-image",
        "Google: Nano Banana Pro (Gemini 3 Pro Image)",
        ("image", "text"),
        ("image", "text"),
        (2.0, 12.0, 0.2, 0.375),
    ),
    _openrouter_image(
        "openai/gpt-5-image",
        "OpenAI: GPT-5 Image",
        ("image", "text"),
        ("image", "text"),
        (10.0, 10.0, 1.25, 0.0),
    ),
)
# The built-in classifier rows (DE38b2): OpenRouter's decision models on
# TypeSafe's System One protocol, which OpenRouter serves at
# ``/api/v1/systemone`` (Pi ``catalog/sources/openrouter.ts``: type
# classifier, api ``typesafe-system-one``, base URL
# ``https://openrouter.ai/api/v1``, OpenRouter's image form, no opt-in
# header). Hand-authored like ``catalog_data``'s chat rows and deliberately
# smaller than Pi's generated table: the one row values come from Pi's
# generated OpenRouter catalog (``~typesafe/jev-latest``).
BUILTIN_CLASSIFIER_MODEL_ROWS: Final[tuple[NativeClassifierModelSpec, ...]] = (
    NativeClassifierModelSpec(
        provider_name="openrouter",
        model_id="~typesafe/jev-latest",
        display_name="TypeSafe: Jev Latest",
        api="typesafe-system-one",
        context_window=262_144,
        base_url="https://openrouter.ai/api/v1",
        input=("text", "image"),
        cost=NativeModelCost(input=0.042),
        compat=MappingProxyType(
            {"imageInput": "state-image-urls", "sendImageOptInHeader": False}
        ),
    ),
)


def model_type_of(row: AnyModelSpec) -> ModelType:
    """Pi ``getModelType``."""

    if isinstance(row, NativeImageModelSpec):
        return "image"
    if isinstance(row, NativeClassifierModelSpec):
        return "classifier"
    return "chat"


class ModelCatalogCancelled(Exception):
    """An availability read stopped because its call was cancelled."""


class CatalogStateView(Protocol):
    """What the typed catalog reads of the merged catalog state
    (``catalog_state.ProviderCatalogState``)."""

    def get_all(self) -> list[NativeModelSpec]: ...

    def provider_configured(self, provider: str) -> bool: ...

    def filter_account_models(
        self, rows: list[NativeModelSpec]
    ) -> list[NativeModelSpec]: ...


class ModelCatalogPort(Protocol):
    """The typed reads codemode's catalog globals answer from (Pi
    ``Models``' ``*OfType`` accessors)."""

    def models_of_type(
        self, model_type: ModelType, provider: str | None = None
    ) -> list[AnyModelSpec]: ...

    def model_of_type(
        self, model_type: ModelType, provider: str, model_id: str
    ) -> AnyModelSpec | None: ...

    def available_of_type(
        self,
        model_type: ModelType,
        provider: str | None = None,
        *,
        cancel: threading.Event | None = None,
    ) -> list[AnyModelSpec]: ...


@dataclass(frozen=True, slots=True)
class TypedModelCatalog:
    """The merged catalog state's chat rows plus the image and classifier
    rows, read as they are at each call (nothing is cached or refreshed
    here)."""

    state: CatalogStateView
    image_rows: Sequence[NativeImageModelSpec] = BUILTIN_IMAGE_MODEL_ROWS
    classifier_rows: Sequence[NativeClassifierModelSpec] = BUILTIN_CLASSIFIER_MODEL_ROWS

    def _rows(self, model_type: ModelType) -> list[AnyModelSpec]:
        if model_type == "chat":
            return list(self.state.get_all())
        if model_type == "image":
            return list(self.image_rows)
        if model_type == "classifier":
            return list(self.classifier_rows)
        raise ValueError(f"Unknown model type {model_type!r}")

    def models_of_type(
        self, model_type: ModelType, provider: str | None = None
    ) -> list[AnyModelSpec]:
        rows = self._rows(model_type)
        if provider is None:
            return rows
        return [row for row in rows if row.provider_name == provider]

    def model_of_type(
        self, model_type: ModelType, provider: str, model_id: str
    ) -> AnyModelSpec | None:
        return next(
            (
                row
                for row in self.models_of_type(model_type, provider)
                if row.model_id == model_id
            ),
            None,
        )

    def available_of_type(
        self,
        model_type: ModelType,
        provider: str | None = None,
        *,
        cancel: threading.Event | None = None,
    ) -> list[AnyModelSpec]:
        authed: dict[str, bool] = {}
        available: list[AnyModelSpec] = []
        for row in self.models_of_type(model_type, provider):
            name = row.provider_name
            if name not in authed:
                _check(cancel)
                authed[name] = self.state.provider_configured(name)
            if authed[name]:
                available.append(row)
        if model_type == "chat":
            # Chat rows only; the account filter keeps their order.
            chat = [row for row in available if isinstance(row, NativeModelSpec)]
            available = list(self.state.filter_account_models(chat))
        _check(cancel)
        return available


def _check(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise ModelCatalogCancelled("The model catalog read was cancelled")


def _cost(cost: NativeModelCost) -> dict[str, Any]:
    value: dict[str, Any] = {
        "input": cost.input,
        "output": cost.output,
        "cacheRead": cost.cache_read,
        "cacheWrite": cost.cache_write,
    }
    if cost.tiers:
        value["tiers"] = [
            {
                "inputTokensAbove": tier.input_tokens_above,
                "input": tier.input,
                "output": tier.output,
                "cacheRead": tier.cache_read,
                "cacheWrite": tier.cache_write,
            }
            for tier in cost.tiers
        ]
    return value


def public_model_info(row: AnyModelSpec) -> dict[str, Any]:
    """A row as scripts see it, in Pi's JSON keys: a new value each call,
    without base URL, headers, compatibility data or auth state."""

    info: dict[str, Any] = {
        "id": row.model_id,
        "name": row.display_name,
        "api": row.api,
        "provider": row.provider_name,
        "type": model_type_of(row),
        "input": list(row.input),
        "cost": _cost(row.cost),
    }
    if isinstance(row, NativeImageModelSpec):
        info["output"] = list(row.output)
    elif isinstance(row, NativeClassifierModelSpec):
        info["contextWindow"] = row.context_window
    else:
        info["reasoning"] = row.reasoning
        if row.thinking_level_map:
            info["thinkingLevelMap"] = dict(row.thinking_level_map)
        info["contextWindow"] = row.context_window
        info["maxTokens"] = row.max_tokens
    return info


__all__ = [
    "BUILTIN_CLASSIFIER_MODEL_ROWS",
    "BUILTIN_IMAGE_MODEL_ROWS",
    "MODEL_TYPES",
    "AnyModelSpec",
    "CatalogStateView",
    "ModelCatalogCancelled",
    "ModelCatalogPort",
    "ModelType",
    "NativeClassifierModelSpec",
    "NativeImageModelSpec",
    "TypedModelCatalog",
    "model_type_of",
    "public_model_info",
]
