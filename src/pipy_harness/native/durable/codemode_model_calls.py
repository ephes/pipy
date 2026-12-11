"""``models.classify`` and ``models.generate_images`` of durable codemode
scripts: request checks and result contract (DE38b1).

Pi durable 1.5.0 (pin ``f9a26365``) ``src/codemode/models.ts``
(``resolveModel``, ``checkClassifierContext``, ``checkImagesContext``,
``modelResult``, the ``execute`` of ``createModelTools``), in Python
spelling (DE38 decision 5):

- :func:`classify_call` and :func:`generate_images_call` are what each
  hidden child runs (DE38b5 routes the two globals there): resolve the
  script's model by provider and id against the trusted typed catalog
  (:func:`resolve_model`; anything else the script put on the model, a
  URL, headers, an API, is ignored), check the context
  (:func:`check_classifier_context`, :func:`check_images_context`), then
  call the host port
  (:class:`~pipy_harness.native.model_operations.ModelOperationsPort`)
  with the trusted row, the checked context and the call's cancellation
  and telemetry.
- A lookup or validation failure raises :class:`ModelCallError` before
  any transport: the script's call rejects with an actionable message.
- Everything the port returns resolves (:func:`model_result`): the whole
  detached provider result is the structured output, a short text
  summarizes it, optional usage is the execution spend (charged under the
  child's name when it settles, DE38b4), and only ``stopReason`` ``"stop"`` is a success; a provider-declared
  failure resolves with its value and marks the call's row as an error.

See ``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38b1).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal, cast

from pipy_harness.native.agent.messages import AgentMessageUsage
from pipy_harness.native.agent.usage_json import usage_from_json
from pipy_harness.native.catalog_types import (
    MODEL_TYPES,
    AnyModelSpec,
    ModelCatalogPort,
    NativeClassifierModelSpec,
    NativeImageModelSpec,
)
from pipy_harness.native.durable.codemode_models import (
    GET_AVAILABLE_OF_TYPE,
    GET_MODEL_OF_TYPE,
    describe_value,
)
from pipy_harness.native.model_operations import ModelCallOptions, ModelOperationsPort
from pipy_harness.native.tools.base import ToolExecutionResult

CLASSIFY: Final = "models.classify"
GENERATE_IMAGES: Final = "models.generate_images"
# The summary text's bound; the structured output keeps the whole message.
SUMMARY_MAX_LENGTH: Final = 4096

CLASSIFIER_CONTEXT_SHAPE: Final = (
    '{ state: { ... }, images?: [{ type: "image", data: <base64>, mimeType }], '
    'questions: { <id>: { type: "choice", instructions, criteria: { <label>: '
    '<meaning> } } | { type: "score", instructions, criteria: [<lowest level>, '
    '..., <highest level>] } | { type: "bool", instructions, criteria: { true: '
    "<meaning>, false: <meaning> } } } }"
)
IMAGES_CONTEXT_SHAPE: Final = (
    '{ input: [{ type: "text", text: <prompt> }, ...optional { type: "image", '
    "data: <base64>, mimeType } references] }"
)
_MISSING = object()


class ModelCallError(ValueError):
    """A model call the script must fix: an unknown or wrong model, or a
    context of the wrong shape. Nothing was sent."""


def _with_article(word: str) -> str:
    return f"{'an' if word[0] in 'aeiou' else 'a'} {word}"


def _described(value: Any) -> str:
    return "None" if value is _MISSING else describe_value(value)


def _shown(value: Any) -> str:
    """A scalar the script gave, as Pi's ``JSON.stringify`` in Python
    spelling (``None``, ``True``)."""

    if value is None or value is _MISSING:
        return "None"
    if isinstance(value, bool):
        return str(value)
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return describe_value(value)


def resolve_model(
    name: str,
    model_type: Literal["classifier", "image"],
    model: Any,
    catalog: ModelCatalogPort,
) -> AnyModelSpec:
    """The trusted catalog row the script's model names, by its
    ``provider`` and ``id`` only (Pi ``resolveModel``)."""

    hint = (
        f"List the {model_type} models you can use with "
        f'{GET_AVAILABLE_OF_TYPE}("{model_type}").'
    )
    if (
        not isinstance(model, Mapping)
        or not isinstance(model.get("provider"), str)
        or not isinstance(model.get("id"), str)
    ):
        none_hint = (
            f" {GET_MODEL_OF_TYPE}() returns None for an unknown provider or id."
            if model is None
            else ""
        )
        raise ModelCallError(
            f"{name}() expects {_with_article(model_type)} model as its first "
            f"argument, got {describe_value(model)}.{none_hint} {hint}"
        )
    provider, model_id = model["provider"], model["id"]
    row = catalog.model_of_type(model_type, provider, model_id)
    if row is not None:
        return row
    actual = next(
        (
            other
            for other in MODEL_TYPES
            if other != model_type
            and catalog.model_of_type(other, provider, model_id) is not None
        ),
        None,
    )
    raise ModelCallError(
        f'"{provider}/{model_id}" is {_with_article(actual)} model, not '
        f"{_with_article(model_type)} model. {hint}"
        if actual is not None
        else f'Unknown {model_type} model "{provider}/{model_id}". {hint}'
    )


def _image_block(value: Any) -> bool:
    return (
        isinstance(value, Mapping)
        and value.get("type") == "image"
        and isinstance(value.get("data"), str)
        and isinstance(value.get("mimeType"), str)
    )


def _strings(values: list[Any]) -> bool:
    return bool(values) and all(isinstance(value, str) for value in values)


def _classifier_failure(problem: str) -> ModelCallError:
    return ModelCallError(
        f"{CLASSIFY}() {problem}. Expected context: {CLASSIFIER_CONTEXT_SHAPE}."
    )


def _check_classifier_images(images: Any) -> None:
    if images is _MISSING:
        return
    if not isinstance(images, list):
        raise _classifier_failure(
            f"context.images must be a list, got {_described(images)}"
        )
    for index, image in enumerate(images):
        if not _image_block(image):
            raise _classifier_failure(
                f"context.images[{index}] must be an image block, got "
                + describe_value(image)
            )


def _criteria_problem(kind: Any, criteria: Any) -> str | None:
    """What is wrong with a question's ``criteria`` for its ``type``."""

    if kind == "choice":
        if isinstance(criteria, Mapping) and _strings(list(criteria.values())):
            return None
        return 'is a "choice" question, so criteria must map each label to its meaning'
    if kind == "score":
        if isinstance(criteria, list) and _strings(criteria):
            return None
        return (
            'is a "score" question, so criteria must list the levels as '
            "strings, lowest first"
        )
    if kind == "bool":
        if (
            isinstance(criteria, Mapping)
            and isinstance(criteria.get("true"), str)
            and isinstance(criteria.get("false"), str)
        ):
            return None
        return (
            'is a "bool" question, so criteria must be { true: string, false: string }'
        )
    return f'.type must be "choice", "score", or "bool", got {_shown(kind)}'


def _check_question(question_id: str, question: Any) -> None:
    at = f"context.questions.{question_id}"
    if not isinstance(question, Mapping):
        raise _classifier_failure(
            f"{at} must be a question object, got {describe_value(question)}"
        )
    if not isinstance(question.get("instructions"), str):
        raise _classifier_failure(f"{at}.instructions must be a string")
    problem = _criteria_problem(
        question.get("type", _MISSING), question.get("criteria")
    )
    if problem is not None:
        separator = "" if problem.startswith(".") else " "
        raise _classifier_failure(f"{at}{separator}{problem}")


def check_classifier_context(context: Any) -> Mapping[str, Any]:
    """Pi ``checkClassifierContext``: the context as given, or a
    :class:`ModelCallError` naming the problem and the expected shape."""

    if not isinstance(context, Mapping):
        raise _classifier_failure(
            "expects a context object as its second argument, got "
            + describe_value(context)
        )
    state = context.get("state", _MISSING)
    if not isinstance(state, Mapping):
        raise _classifier_failure(
            f"context.state must be an object, got {_described(state)}"
        )
    _check_classifier_images(context.get("images", _MISSING))
    questions = context.get("questions", _MISSING)
    if not isinstance(questions, Mapping) or not questions:
        raise _classifier_failure(
            "context.questions must map question IDs to questions, got "
            + _described(questions)
        )
    for question_id, question in questions.items():
        _check_question(question_id, question)
    return context


def check_images_context(context: Any) -> Mapping[str, Any]:
    """Pi ``checkImagesContext``: a non-empty list of text or image
    blocks (an image-only input is accepted, as Pi's)."""

    def fail(problem: str) -> ModelCallError:
        return ModelCallError(
            f"{GENERATE_IMAGES}() {problem}. Expected context: {IMAGES_CONTEXT_SHAPE}."
        )

    if not isinstance(context, Mapping):
        raise fail(
            "expects a context object as its second argument, got "
            + describe_value(context)
        )
    blocks = context.get("input", _MISSING)
    if not isinstance(blocks, list) or not blocks:
        raise fail(
            "context.input must be a non-empty list of blocks, got "
            + _described(blocks)
        )
    for index, block in enumerate(blocks):
        if (
            isinstance(block, Mapping)
            and block.get("type") == "text"
            and isinstance(block.get("text"), str)
        ):
            continue
        if _image_block(block):
            continue
        raise fail(
            f"context.input[{index}] must be a text or image block, got "
            + describe_value(block)
        )
    return context


@dataclass(frozen=True, slots=True)
class ModelCallResult:
    """What a model call resolves to (Pi ``modelResult``): the text
    summary, the whole provider result as structured output, whether the
    call's row is an error, and the execution's usage."""

    output_text: str
    structured_output: dict[str, Any]
    is_error: bool
    usage: AgentMessageUsage | None

    def tool_result(
        self, tool_request_id: str, provider_correlation_id: str | None = None
    ) -> ToolExecutionResult:
        """The hidden child's tool result (DE38b5)."""

        return ToolExecutionResult(
            tool_request_id=tool_request_id,
            provider_correlation_id=provider_correlation_id,
            output_text=self.output_text,
            is_error=self.is_error,
            structured_content=self.structured_output,
            usage=self.usage,
        )


def model_result(label: str, result: Mapping[str, Any]) -> ModelCallResult:
    """Pi ``modelResult``: only ``stopReason`` ``"stop"`` is a success.
    The summary is cut to :data:`SUMMARY_MAX_LENGTH` characters; the
    structured output keeps the whole result."""

    detached = json.loads(json.dumps(result, allow_nan=False))
    stop_reason = detached.get("stopReason")
    ok = stop_reason == "stop"
    text = (
        f"{label} done"
        if ok
        else f"{label} {stop_reason}: {detached.get('errorMessage') or ''}"
    )
    if len(text) > SUMMARY_MAX_LENGTH:
        text = text[: SUMMARY_MAX_LENGTH - 1] + "…"
    usage = detached.get("usage")
    return ModelCallResult(
        output_text=text,
        structured_output=detached,
        is_error=not ok,
        usage=None if usage is None else usage_from_json(usage),
    )


def classify_call(
    model: Any,
    context: Any,
    *,
    catalog: ModelCatalogPort,
    operations: ModelOperationsPort,
    options: ModelCallOptions,
) -> ModelCallResult:
    """``models.classify(model, context)`` (Pi's classify tool)."""

    row = cast(
        NativeClassifierModelSpec, resolve_model(CLASSIFY, "classifier", model, catalog)
    )
    checked = check_classifier_context(context)
    result = operations.classify(row, checked, options)
    return model_result(f"classify {row.provider_name}/{row.model_id}", result)


def generate_images_call(
    model: Any,
    context: Any,
    *,
    catalog: ModelCatalogPort,
    operations: ModelOperationsPort,
    options: ModelCallOptions,
) -> ModelCallResult:
    """``models.generate_images(model, context)`` (Pi's generateImages
    tool)."""

    row = cast(
        NativeImageModelSpec, resolve_model(GENERATE_IMAGES, "image", model, catalog)
    )
    checked = check_images_context(context)
    result = operations.generate_images(row, checked, options)
    return model_result(f"generate_images {row.provider_name}/{row.model_id}", result)


__all__ = [
    "CLASSIFIER_CONTEXT_SHAPE",
    "CLASSIFY",
    "GENERATE_IMAGES",
    "SUMMARY_MAX_LENGTH",
    "IMAGES_CONTEXT_SHAPE",
    "ModelCallError",
    "ModelCallResult",
    "check_classifier_context",
    "check_images_context",
    "classify_call",
    "generate_images_call",
    "model_result",
    "resolve_model",
]
