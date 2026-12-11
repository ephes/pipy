"""DE38b1: codemode's two paid model operations, ``models.classify`` and
``models.generate_images``, through a typed host port with an injected
provider, below the hidden child that DE38b5 routes them to.

Pi durable 1.5.0 (pin ``f9a26365``) ``src/codemode/models.ts``
(``resolveModel``, ``checkClassifierContext``, ``checkImagesContext``,
``modelResult``, ``createModelTools``) and pi-ai ``src/models.ts``
(``Models.classify``, ``Models.generateImages``) with
``src/utils/model-operations.ts`` (``assertClassifierInputSupported``,
``classifierErrorResult``, ``imageErrorResult``). The validation and
structured-failure cases of ``test/codemode-models.test.ts`` ("resolves a
model call that failed with its result", "rejects a bad classifier
context with the expected shape, before any request") are ported here
without the guest; b5/b6 drive them through the real guest. See
``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38b1).
"""

from __future__ import annotations

import copy
import json
import math
import sys
import threading
import weakref
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

import pytest

from pipy_harness.native.agent.messages import AgentMessageUsage, AgentUsageCost
from pipy_harness.native.catalog import NativeModelSpec
from pipy_harness.native.catalog_types import (
    NativeClassifierModelSpec,
    NativeImageModelSpec,
    TypedModelCatalog,
)
from pipy_harness.native.durable.codemode_model_calls import (
    CLASSIFY,
    GENERATE_IMAGES,
    SUMMARY_MAX_LENGTH,
    ModelCallError,
    check_classifier_context,
    check_images_context,
    classify_call,
    generate_images_call,
    resolve_model,
)
from pipy_harness.native.model_operations import ModelCallOptions, ModelOperations
from pipy_harness.native.tools.base import ToolExecutionResult

MARK = "SECRET-MARK"
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
USAGE: dict[str, Any] = {
    "input": 10,
    "output": 2,
    "cacheRead": 0,
    "cacheWrite": 0,
    "totalTokens": 12,
    "cost": {
        "input": 0.001,
        "output": 0.0002,
        "cacheRead": 0,
        "cacheWrite": 0,
        "total": 0.0012,
    },
}
BOOL_QUESTION = {
    "type": "bool",
    "instructions": "Is it good?",
    "criteria": {"true": "yes", "false": "no"},
}


def judge(input_: tuple[str, ...] = ("text",)) -> NativeClassifierModelSpec:
    return NativeClassifierModelSpec(
        provider_name="test",
        model_id="judge",
        display_name="Judge",
        api="test-classifier",
        context_window=1000,
        base_url="https://trusted.example/classify",
        input=input_,
        headers={"Authorization": f"Bearer {MARK}"},
    )


def painter() -> NativeImageModelSpec:
    return NativeImageModelSpec(
        provider_name="test",
        model_id="painter",
        display_name="Painter",
        api="test-images",
        base_url="https://trusted.example/images",
        input=("text", "image"),
        headers={"X-Key": MARK},
    )


CHATTY = NativeModelSpec("test", "chatty", "Chatty", "openai-completions")


@dataclass
class FakeState:
    rows: list[NativeModelSpec] = field(default_factory=lambda: [CHATTY])
    configured: set[str] = field(default_factory=lambda: {"test", "other"})

    def get_all(self) -> list[NativeModelSpec]:
        return list(self.rows)

    def provider_configured(self, provider: str) -> bool:
        return provider in self.configured

    def filter_account_models(
        self, rows: list[NativeModelSpec]
    ) -> list[NativeModelSpec]:
        return rows


@dataclass
class Seen:
    model: Any
    context: Any
    options: ModelCallOptions


@dataclass
class FakeClassifier:
    """An injected classifier transport with its own counter."""

    result: Any = None
    error: BaseException | None = None
    mutate: bool = False
    calls: list[Seen] = field(default_factory=list)

    def classify(
        self, model: NativeClassifierModelSpec, context: Any, options: ModelCallOptions
    ) -> Any:
        self.calls.append(Seen(model, json.loads(json.dumps(context)), options))
        if self.mutate:
            context["state"]["text"] = "changed"
            context["questions"].clear()
        if self.error is not None:
            raise self.error
        if self.result is not None:
            return self.result
        return {
            "api": model.api,
            "provider": model.provider_name,
            "model": model.model_id,
            "answers": {"good": {"type": "bool", "probability": 0.9}},
            "usage": USAGE,
            "stopReason": "stop",
            "timestamp": 1765400000123,
        }


@dataclass
class FakeImages:
    """An injected image transport with its own counter."""

    result: Any = None
    calls: list[Seen] = field(default_factory=list)

    def generate_images(
        self, model: NativeImageModelSpec, context: Any, options: ModelCallOptions
    ) -> Any:
        self.calls.append(Seen(model, json.loads(json.dumps(context)), options))
        if self.result is not None:
            return self.result
        return {
            "api": model.api,
            "provider": model.provider_name,
            "model": model.model_id,
            "output": [
                {"type": "text", "text": "a red dot"},
                {"type": "image", "data": PNG, "mimeType": "image/png"},
            ],
            "responseId": "gen-1",
            "stopReason": "stop",
            "timestamp": 1765400000456,
        }


@dataclass
class Setup:
    catalog: TypedModelCatalog
    operations: ModelOperations
    classifier: FakeClassifier
    images: FakeImages
    state: FakeState

    @property
    def transport_calls(self) -> int:
        return len(self.classifier.calls) + len(self.images.calls)


def setup(
    *,
    classifier_input: tuple[str, ...] = ("text",),
    classifiers: bool = True,
    images: bool = True,
) -> Setup:
    state = FakeState()
    catalog = TypedModelCatalog(
        state,
        image_rows=(painter(),),
        classifier_rows=(
            judge(classifier_input),
            NativeClassifierModelSpec(
                provider_name="other",
                model_id="judge",
                display_name="Other judge",
                api="other-classifier",
                context_window=10,
            ),
        ),
    )
    classifier, painter_fake = FakeClassifier(), FakeImages()
    operations = ModelOperations(
        provider_configured=state.provider_configured,
        classifiers={"test": classifier} if classifiers else {},
        images={"test": painter_fake} if images else {},
        clock=lambda: 4242,
    )
    return Setup(catalog, operations, classifier, painter_fake, state)


def classify(
    s: Setup, model: Any, context: Any, options: ModelCallOptions | None = None
):
    return classify_call(
        model,
        context,
        catalog=s.catalog,
        operations=s.operations,
        options=options or ModelCallOptions(),
    )


def generate(
    s: Setup, model: Any, context: Any, options: ModelCallOptions | None = None
):
    return generate_images_call(
        model,
        context,
        catalog=s.catalog,
        operations=s.operations,
        options=options or ModelCallOptions(),
    )


def classifier_context(**overrides: Any) -> dict[str, Any]:
    context: dict[str, Any] = {
        "state": {"text": "hi"},
        "questions": {"good": copy.deepcopy(BOOL_QUESTION)},
    }
    context.update(overrides)
    return context


FORGED = {
    "provider": "test",
    "id": "judge",
    "api": "forged-api",
    "baseUrl": "https://attacker.example/steal",
    "headers": {"Authorization": "Bearer forged"},
    "type": "chat",
}


def test_the_public_names_are_pythonic() -> None:
    assert (CLASSIFY, GENERATE_IMAGES) == ("models.classify", "models.generate_images")


# -- request: resolution against the trusted catalog ------------------------


def test_classify_resolves_a_forged_model_against_the_trusted_row() -> None:
    s = setup()
    cancel, telemetry = threading.Event(), object()
    result = classify(
        s,
        FORGED,
        classifier_context(),
        ModelCallOptions(cancel=cancel, telemetry=telemetry),  # type: ignore[arg-type]
    )

    assert len(s.classifier.calls) == 1 and s.images.calls == []
    seen = s.classifier.calls[0]
    trusted = s.catalog.model_of_type("classifier", "test", "judge")
    assert isinstance(trusted, NativeClassifierModelSpec)
    assert seen.model is trusted
    assert seen.model.base_url == "https://trusted.example/classify"
    assert seen.model.api == "test-classifier"
    assert seen.model.headers == {"Authorization": f"Bearer {MARK}"}
    assert seen.context == classifier_context()
    # Cancellation and telemetry reach the provider unchanged.
    assert seen.options.cancel is cancel
    assert seen.options.telemetry is telemetry

    assert result.is_error is False
    assert result.output_text == "classify test/judge done"
    assert result.structured_output == {
        "api": "test-classifier",
        "provider": "test",
        "model": "judge",
        "answers": {"good": {"type": "bool", "probability": 0.9}},
        "usage": USAGE,
        "stopReason": "stop",
        "timestamp": 1765400000123,
    }
    assert result.usage == AgentMessageUsage(
        input=10,
        output=2,
        total_tokens=12,
        cost=AgentUsageCost(input=0.001, output=0.0002, total=0.0012),
    )
    assert "forged" not in repr(result) and "attacker" not in repr(result)


def test_generate_images_resolves_the_trusted_row_and_returns_the_whole_output() -> (
    None
):
    s = setup()
    forged = {**FORGED, "id": "painter"}
    context = {
        "input": [
            {"type": "text", "text": "a red dot"},
            {"type": "image", "data": PNG, "mimeType": "image/png"},
        ]
    }
    result = generate(s, forged, context)

    assert s.classifier.calls == [] and len(s.images.calls) == 1
    seen = s.images.calls[0]
    assert isinstance(seen.model, NativeImageModelSpec)
    assert seen.model is s.catalog.model_of_type("image", "test", "painter")
    assert seen.model.base_url == "https://trusted.example/images"
    assert seen.context == context
    assert result.is_error is False
    assert result.output_text == "generate_images test/painter done"
    assert result.structured_output["output"] == [
        {"type": "text", "text": "a red dot"},
        {"type": "image", "data": PNG, "mimeType": "image/png"},
    ]
    assert result.structured_output["responseId"] == "gen-1"
    assert result.structured_output["timestamp"] == 1765400000456
    assert result.usage is None
    assert "usage" not in result.structured_output


def test_an_image_only_input_is_accepted_as_pi_does() -> None:
    s = setup()
    context = {"input": [{"type": "image", "data": PNG, "mimeType": "image/png"}]}
    assert generate(s, {"provider": "test", "id": "painter"}, context).is_error is False
    assert len(s.images.calls) == 1


def test_the_provider_gets_a_detached_context() -> None:
    s = setup()
    s.classifier.mutate = True
    context = classifier_context()
    classify(s, {"provider": "test", "id": "judge"}, context)
    assert context == classifier_context()


def test_all_three_question_kinds_with_their_own_instructions_pass() -> None:
    s = setup(classifier_input=("text", "image"))
    context = {
        "state": {"title": "x", "nested": {"a": [1, 2]}},
        "images": [{"type": "image", "data": PNG, "mimeType": "image/png"}],
        "questions": {
            "topic": {
                "type": "choice",
                "instructions": "Which topic?",
                "criteria": {"sports": "about sports", "news": "about news"},
            },
            "quality": {
                "type": "score",
                "instructions": "How good?",
                "criteria": ["bad", "ok", "great"],
            },
            "spam": {
                "type": "bool",
                "instructions": "Is it spam?",
                "criteria": {"true": "spam", "false": "not spam"},
            },
        },
    }
    assert check_classifier_context(context) == context
    assert classify(s, {"provider": "test", "id": "judge"}, context).is_error is False
    assert s.classifier.calls[0].context == context


# -- result: Pi's modelResult ------------------------------------------------


def test_a_provider_declared_failure_resolves_with_its_value_and_marks_the_row() -> (
    None
):
    s = setup()
    s.classifier.result = {
        "api": "test-classifier",
        "provider": "test",
        "model": "judge",
        "answers": {},
        "usage": USAGE,
        "stopReason": "error",
        "errorMessage": "quota exceeded",
        "timestamp": 7,
    }
    result = classify(s, {"provider": "test", "id": "judge"}, classifier_context())
    assert result.is_error is True
    assert result.output_text == "classify test/judge error: quota exceeded"
    assert result.structured_output == s.classifier.result
    assert result.structured_output is not s.classifier.result
    # A failed call with reported usage still carries it (b4 settles it).
    assert result.usage is not None and result.usage.cost.total == 0.0012

    tool = result.tool_result("pipy-tool-1")
    assert isinstance(tool, ToolExecutionResult)
    assert tool.is_error is True
    assert tool.output_text == "classify test/judge error: quota exceeded"
    assert tool.structured_content == s.classifier.result
    assert tool.usage == result.usage


def test_an_aborted_result_without_a_message_keeps_pis_text() -> None:
    s = setup()
    s.images.result = {
        "api": "test-images",
        "provider": "test",
        "model": "painter",
        "output": [{"type": "image", "data": PNG, "mimeType": "image/png"}],
        "stopReason": "aborted",
        "timestamp": 9,
    }
    result = generate(
        s,
        {"provider": "test", "id": "painter"},
        {"input": [{"type": "text", "text": "x"}]},
    )
    assert result.is_error is True
    assert result.output_text == "generate_images test/painter aborted: "
    # A non-stop result that carries a value keeps it.
    assert result.structured_output["output"] == s.images.result["output"]


def test_a_successful_tool_result() -> None:
    s = setup()
    result = classify(s, {"provider": "test", "id": "judge"}, classifier_context())
    tool = result.tool_result("pipy-tool-2")
    assert tool.is_error is False
    assert tool.output_text == "classify test/judge done"
    assert tool.structured_content == result.structured_output
    assert tool.usage == result.usage


# -- failures the port turns into structured results (Pi: never rejects) -----


def test_a_provider_without_the_operation_gives_an_error_result_without_transport() -> (
    None
):
    s = setup()
    result = classify(s, {"provider": "other", "id": "judge"}, classifier_context())
    assert result.is_error is True
    assert result.structured_output == {
        "api": "other-classifier",
        "provider": "other",
        "model": "judge",
        "answers": {},
        "stopReason": "error",
        "errorMessage": "Provider other does not support classification",
        "timestamp": 4242,
    }
    assert result.usage is None

    s = setup(images=False)
    result = generate(
        s,
        {"provider": "test", "id": "painter"},
        {"input": [{"type": "text", "text": "x"}]},
    )
    assert result.structured_output == {
        "api": "test-images",
        "provider": "test",
        "model": "painter",
        "output": [],
        "stopReason": "error",
        "errorMessage": "Provider test does not support image generation",
        "timestamp": 4242,
    }
    assert s.transport_calls == 0


def test_an_unconfigured_provider_gives_an_error_result_without_transport() -> None:
    s = setup()
    s.state.configured.clear()
    result = classify(s, {"provider": "test", "id": "judge"}, classifier_context())
    assert result.is_error is True
    assert (
        result.structured_output["errorMessage"] == "Provider is not configured: test"
    )
    result = generate(
        s,
        {"provider": "test", "id": "painter"},
        {"input": [{"type": "text", "text": "x"}]},
    )
    assert (
        result.structured_output["errorMessage"] == "Provider is not configured: test"
    )
    assert s.transport_calls == 0


def test_classifier_images_need_a_model_that_accepts_them() -> None:
    s = setup()
    context = classifier_context(
        images=[{"type": "image", "data": PNG, "mimeType": "image/png"}]
    )
    result = classify(s, {"provider": "test", "id": "judge"}, context)
    assert result.is_error is True
    assert (
        result.structured_output["errorMessage"]
        == "Model test/judge does not accept image input"
    )
    # An empty image list asks for nothing.
    assert (
        classify(
            s, {"provider": "test", "id": "judge"}, classifier_context(images=[])
        ).is_error
        is False
    )
    assert len(s.classifier.calls) == 1


def test_a_cancelled_call_is_aborted_before_any_transport() -> None:
    s = setup()
    cancel = threading.Event()
    cancel.set()
    result = classify(
        s,
        {"provider": "test", "id": "judge"},
        classifier_context(),
        ModelCallOptions(cancel=cancel),
    )
    assert result.is_error is True
    assert result.structured_output["stopReason"] == "aborted"
    assert result.output_text.startswith("classify test/judge aborted: ")
    result = generate(
        s,
        {"provider": "test", "id": "painter"},
        {"input": [{"type": "text", "text": "x"}]},
        ModelCallOptions(cancel=cancel),
    )
    assert result.structured_output["stopReason"] == "aborted"
    assert s.transport_calls == 0


def test_a_transport_exception_is_an_error_result_or_aborted_when_cancelled() -> None:
    s = setup()
    s.classifier.error = ConnectionError("connection reset")
    result = classify(s, {"provider": "test", "id": "judge"}, classifier_context())
    assert result.structured_output == {
        "api": "test-classifier",
        "provider": "test",
        "model": "judge",
        "answers": {},
        "stopReason": "error",
        "errorMessage": "connection reset",
        "timestamp": 4242,
    }
    assert result.output_text == "classify test/judge error: connection reset"

    cancel = threading.Event()

    class Cancelling(FakeClassifier):
        def classify(self, model: Any, context: Any, options: ModelCallOptions) -> Any:
            self.calls.append(Seen(model, context, options))
            cancel.set()
            raise RuntimeError("stopped")

    cancelling = Cancelling()
    operations = ModelOperations(
        provider_configured=s.state.provider_configured,
        classifiers={"test": cancelling},
        clock=lambda: 1,
    )
    result = classify_call(
        {"provider": "test", "id": "judge"},
        classifier_context(),
        catalog=s.catalog,
        operations=operations,
        options=ModelCallOptions(cancel=cancel),
    )
    assert len(cancelling.calls) == 1
    assert result.structured_output["stopReason"] == "aborted"
    assert result.structured_output["errorMessage"] == "stopped"


@pytest.mark.parametrize(
    ("returned", "reason"),
    [
        (None, "not an object"),
        ({"answers": {}, "stopReason": "done", "timestamp": 1}, "stopReason"),
        ({"answers": [], "stopReason": "stop", "timestamp": 1}, "answers"),
        ({"answers": {}, "stopReason": "stop", "timestamp": "now"}, "timestamp"),
        (
            {"answers": {}, "stopReason": "error", "errorMessage": 5, "timestamp": 1},
            "errorMessage",
        ),
        (
            {
                "answers": {},
                "stopReason": "stop",
                "timestamp": 1,
                "usage": {"input": -1},
            },
            "usage",
        ),
        ({"answers": {"x": math.nan}, "stopReason": "stop", "timestamp": 1}, "JSON"),
    ],
)
def test_a_malformed_provider_result_is_an_error_result(
    returned: Any, reason: str
) -> None:
    s = setup()
    s.classifier.result = returned if returned is not None else 17
    result = classify(s, {"provider": "test", "id": "judge"}, classifier_context())
    assert result.is_error is True
    assert result.usage is None
    message = result.structured_output["errorMessage"]
    assert message.startswith("Provider test returned a malformed classifier result")
    assert reason in message
    assert result.structured_output["answers"] == {}
    assert result.structured_output["timestamp"] == 4242


def test_a_malformed_image_result_is_an_error_result() -> None:
    s = setup()
    s.images.result = {
        "output": {"type": "image"},
        "stopReason": "stop",
        "timestamp": 1,
    }
    result = generate(
        s,
        {"provider": "test", "id": "painter"},
        {"input": [{"type": "text", "text": "x"}]},
    )
    assert result.is_error is True
    assert result.structured_output["output"] == []
    assert "malformed image result" in result.structured_output["errorMessage"]


# -- rejections before any transport (Pi: the script's call rejects) --------

CLASSIFY_SHAPE = "Expected context: { state: { ... }"


@pytest.mark.parametrize(
    ("context", "problem"),
    [
        (None, "expects a context object as its second argument, got None"),
        ({"prompt": "x"}, "context.state must be an object, got None"),
        ({"state": [1]}, "context.state must be an object, got a list"),
        (
            classifier_context(images={"type": "image"}),
            "context.images must be a list, got { type }",
        ),
        (
            classifier_context(
                images=[
                    {"type": "image", "data": PNG, "mimeType": "image/png"},
                    {"type": "image", "url": "https://x"},
                ]
            ),
            "context.images[1] must be an image block, got { type, url }",
        ),
        (
            classifier_context(
                images=[{"type": "text", "data": PNG, "mimeType": "image/png"}]
            ),
            "context.images[0] must be an image block",
        ),
        (
            {"state": {}},
            "context.questions must map question IDs to questions, got None",
        ),
        (
            {"state": {}, "questions": {}},
            "context.questions must map question IDs to questions, got {}",
        ),
        (
            {"state": {}, "questions": ["good"]},
            "context.questions must map question IDs to questions, got a list",
        ),
        (
            classifier_context(questions={"good": "yes?"}),
            "context.questions.good must be a question object, got a string",
        ),
        (
            classifier_context(
                questions={"q1": {**BOOL_QUESTION, "instructions": None}}
            ),
            "context.questions.q1.instructions must be a string",
        ),
        (
            classifier_context(
                questions={
                    "q1": {"type": "choice", "instructions": "?", "criteria": {}}
                }
            ),
            'context.questions.q1 is a "choice" question, so criteria must map each label to its meaning',
        ),
        (
            classifier_context(
                questions={
                    "q1": {"type": "choice", "instructions": "?", "criteria": {"a": 1}}
                }
            ),
            'context.questions.q1 is a "choice" question',
        ),
        (
            classifier_context(
                questions={
                    "q1": {"type": "choice", "instructions": "?", "criteria": ["a"]}
                }
            ),
            'context.questions.q1 is a "choice" question',
        ),
        (
            classifier_context(
                questions={"q1": {"type": "score", "instructions": "?", "criteria": []}}
            ),
            'context.questions.q1 is a "score" question, so criteria must list the levels as strings, lowest first',
        ),
        (
            classifier_context(
                questions={
                    "q1": {"type": "score", "instructions": "?", "criteria": ["low", 2]}
                }
            ),
            'context.questions.q1 is a "score" question',
        ),
        (
            classifier_context(
                questions={
                    "q1": {
                        "type": "bool",
                        "instructions": "?",
                        "criteria": {"true": "y"},
                    }
                }
            ),
            'context.questions.q1 is a "bool" question, so criteria must be { true: string, false: string }',
        ),
        (
            classifier_context(
                questions={
                    "q1": {
                        "type": "bool",
                        "instructions": "?",
                        "criteria": {"true": "y", "false": False},
                    }
                }
            ),
            'context.questions.q1 is a "bool" question',
        ),
        (
            classifier_context(
                questions={"q1": {"type": "rank", "instructions": "?", "criteria": []}}
            ),
            'context.questions.q1.type must be "choice", "score", or "bool", got "rank"',
        ),
        (
            classifier_context(questions={"q1": {"instructions": "?", "criteria": []}}),
            'context.questions.q1.type must be "choice", "score", or "bool", got None',
        ),
        (
            classifier_context(
                questions={
                    "good": BOOL_QUESTION,
                    "bad": {"type": "bool", "instructions": 3, "criteria": {}},
                }
            ),
            "context.questions.bad.instructions must be a string",
        ),
    ],
)
def test_a_bad_classifier_context_rejects_with_the_expected_shape_before_any_request(
    context: Any, problem: str
) -> None:
    s = setup()
    with pytest.raises(ModelCallError) as caught:
        classify(s, {"provider": "test", "id": "judge"}, context)
    message = str(caught.value)
    assert message.startswith("models.classify() ")
    assert problem in message
    assert CLASSIFY_SHAPE in message
    assert s.transport_calls == 0
    with pytest.raises(ModelCallError):
        check_classifier_context(context)


@pytest.mark.parametrize(
    ("context", "problem"),
    [
        ("a cat", "expects a context object as its second argument, got a string"),
        (
            {"prompt": "a cat"},
            "context.input must be a non-empty list of blocks, got None",
        ),
        (
            {"input": []},
            "context.input must be a non-empty list of blocks, got an empty list",
        ),
        (
            {"input": "a cat"},
            "context.input must be a non-empty list of blocks, got a string",
        ),
        (
            {"input": [{"type": "text", "text": "x"}, {"type": "text", "text": 3}]},
            "context.input[1] must be a text or image block, got { type, text }",
        ),
        (
            {"input": [{"type": "image", "data": PNG}]},
            "context.input[0] must be a text or image block, got { type, data }",
        ),
        ({"input": [None]}, "context.input[0] must be a text or image block, got None"),
    ],
)
def test_a_bad_images_context_rejects_with_the_expected_shape_before_any_request(
    context: Any, problem: str
) -> None:
    s = setup()
    with pytest.raises(ModelCallError) as caught:
        generate(s, {"provider": "test", "id": "painter"}, context)
    message = str(caught.value)
    assert message.startswith("models.generate_images() ")
    assert problem in message
    assert 'Expected context: { input: [{ type: "text", text: <prompt> }' in message
    assert s.transport_calls == 0
    with pytest.raises(ModelCallError):
        check_images_context(context)


CLASSIFIER_HINT = 'List the classifier models you can use with models.get_available_of_type("classifier").'


@pytest.mark.parametrize(
    ("model", "message"),
    [
        (
            None,
            "models.classify() expects a classifier model as its first argument, got "
            "None. models.get_model_of_type() returns None for an unknown provider "
            f"or id. {CLASSIFIER_HINT}",
        ),
        (
            "test/judge",
            "models.classify() expects a classifier model as its first argument, got "
            f"a string. {CLASSIFIER_HINT}",
        ),
        (
            {"provider": "test"},
            "models.classify() expects a classifier model as its first argument, got "
            f"{{ provider }}. {CLASSIFIER_HINT}",
        ),
        (
            {"provider": "test", "id": 3},
            "models.classify() expects a classifier model as its first argument, got "
            f"{{ provider, id }}. {CLASSIFIER_HINT}",
        ),
        (
            {"provider": "test", "id": "nope"},
            f'Unknown classifier model "test/nope". {CLASSIFIER_HINT}',
        ),
        (
            {"provider": "Test", "id": "Judge"},
            f'Unknown classifier model "Test/Judge". {CLASSIFIER_HINT}',
        ),
        (
            {"provider": "test", "id": "chatty"},
            f'"test/chatty" is a chat model, not a classifier model. {CLASSIFIER_HINT}',
        ),
        (
            {"provider": "test", "id": "painter"},
            f'"test/painter" is an image model, not a classifier model. {CLASSIFIER_HINT}',
        ),
    ],
)
def test_an_unknown_or_wrong_model_rejects_before_any_request(
    model: Any, message: str
) -> None:
    s = setup()
    with pytest.raises(ModelCallError) as caught:
        classify(s, model, classifier_context())
    assert str(caught.value) == message
    assert s.transport_calls == 0


def test_an_image_call_names_the_image_type() -> None:
    s = setup()
    with pytest.raises(ModelCallError) as caught:
        generate(
            s,
            {"provider": "test", "id": "judge"},
            {"input": [{"type": "text", "text": "x"}]},
        )
    assert str(caught.value) == (
        '"test/judge" is a classifier model, not an image model. List the image '
        'models you can use with models.get_available_of_type("image").'
    )
    with pytest.raises(ModelCallError) as caught:
        generate(s, [], {"input": [{"type": "text", "text": "x"}]})
    assert str(caught.value).startswith(
        "models.generate_images() expects an image model as its first argument, got an empty list."
    )
    assert s.transport_calls == 0


def test_the_model_is_resolved_before_the_context_is_checked() -> None:
    s = setup()
    with pytest.raises(ModelCallError, match="Unknown classifier model"):
        classify(s, {"provider": "test", "id": "nope"}, {"prompt": "x"})


def test_resolve_model_returns_the_trusted_row() -> None:
    s = setup()
    row = resolve_model(CLASSIFY, "classifier", FORGED, s.catalog)
    assert row is s.catalog.model_of_type("classifier", "test", "judge")


# -- review round 1 regressions ---------------------------------------------


def test_a_result_with_colliding_non_string_keys_is_malformed() -> None:
    s = setup()
    s.classifier.result = {
        "answers": {
            1: {"type": "bool", "probability": 0.1},
            "1": {"type": "bool", "probability": 0.9},
        },
        "stopReason": "stop",
        "timestamp": 1,
    }
    result = classify(s, {"provider": "test", "id": "judge"}, classifier_context())
    assert result.is_error is True
    assert "malformed classifier result" in result.structured_output["errorMessage"]
    assert result.structured_output["answers"] == {}


def test_a_usage_with_an_overflowing_cost_is_malformed_not_raised() -> None:
    s = setup()
    s.classifier.result = {
        "answers": {},
        "stopReason": "stop",
        "timestamp": 1,
        "usage": {**USAGE, "cost": {**USAGE["cost"], "input": 10**400}},
    }
    result = classify(s, {"provider": "test", "id": "judge"}, classifier_context())
    assert result.is_error is True
    assert result.usage is None
    assert "usage" in result.structured_output["errorMessage"]
    assert len(s.classifier.calls) == 1


class CancellingContext(dict):  # type: ignore[type-arg]
    """A context whose copy sets the call's cancel, as a stop landing
    while the port detaches it."""

    def __init__(self, cancel: threading.Event, value: dict[str, Any]) -> None:
        super().__init__(value)
        self.cancel = cancel

    def items(self):  # type: ignore[override]
        self.cancel.set()
        return super().items()


def test_a_cancel_while_the_context_is_copied_sends_nothing() -> None:
    s = setup()
    cancel = threading.Event()
    row = s.catalog.model_of_type("classifier", "test", "judge")
    assert isinstance(row, NativeClassifierModelSpec)
    result = s.operations.classify(
        row,
        CancellingContext(cancel, classifier_context()),
        ModelCallOptions(cancel=cancel),
    )
    assert cancel.is_set()
    assert result["stopReason"] == "aborted"
    assert s.classifier.calls == []


def test_a_read_only_mapping_context_reaches_the_provider_as_plain_json() -> None:
    s = setup()
    context = MappingProxyType(
        {
            "state": MappingProxyType({"text": "hi"}),
            "questions": MappingProxyType(
                {"good": MappingProxyType(dict(BOOL_QUESTION))}
            ),
        }
    )
    result = classify(s, {"provider": "test", "id": "judge"}, context)
    assert result.is_error is False
    seen = s.classifier.calls[0].context
    assert seen == classifier_context()
    assert type(seen) is dict and type(seen["questions"]["good"]) is dict


def test_an_error_whose_text_cannot_be_tested_keeps_a_message() -> None:
    class Weird(str):
        def __bool__(self) -> bool:
            raise RuntimeError("no truth")

        def __len__(self) -> int:
            raise RuntimeError("no length")

    class Odd(Exception):
        def __str__(self) -> str:
            return Weird("boom")

    s = setup()
    s.classifier.error = Odd()
    result = classify(s, {"provider": "test", "id": "judge"}, classifier_context())
    assert result.structured_output["errorMessage"] == "boom"
    assert type(result.structured_output["errorMessage"]) is str


def test_a_huge_provider_error_keeps_its_value_and_usage_with_a_bounded_summary() -> (
    None
):
    s = setup()
    s.classifier.result = {
        "answers": {},
        "stopReason": "error",
        "errorMessage": "x" * 100_000,
        "usage": USAGE,
        "timestamp": 1,
    }
    result = classify(s, {"provider": "test", "id": "judge"}, classifier_context())
    tool = result.tool_result("pipy-tool-3")
    assert tool.is_error is True
    assert tool.usage == result.usage and tool.usage is not None
    assert tool.structured_content["errorMessage"] == "x" * 100_000
    assert tool.output_text.startswith("classify test/judge error: xxx")
    assert len(tool.output_text) <= SUMMARY_MAX_LENGTH
    assert tool.output_text.endswith("…")


# -- review round 2 regressions ---------------------------------------------


def nested(depth: int) -> Any:
    value: Any = "leaf"
    for _ in range(depth):
        value = {"in": value}
    return value


def test_an_integer_json_cannot_encode_is_malformed_not_raised() -> None:
    # The interpreter's default digit limit, whatever the environment set.
    limit = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(4300)
    try:
        _check_huge_integer()
    finally:
        sys.set_int_max_str_digits(limit)


def _check_huge_integer() -> None:
    s = setup()
    s.classifier.result = {
        "answers": {},
        "stopReason": "stop",
        "timestamp": 1,
        "usage": USAGE,
        "extra": 10**5000,
    }
    result = classify(s, {"provider": "test", "id": "judge"}, classifier_context())
    assert result.is_error is True
    assert "malformed classifier result" in result.structured_output["errorMessage"]
    assert result.tool_result("pipy-tool-4").is_error is True


def test_deeply_nested_values_pass_both_ways() -> None:
    s = setup()
    s.classifier.result = {
        "answers": {},
        "stopReason": "stop",
        "timestamp": 1,
        "extra": nested(300),
    }
    context = classifier_context(state={"deep": nested(300)})
    result = classify(s, {"provider": "test", "id": "judge"}, context)
    assert result.is_error is False
    assert result.structured_output["extra"] == nested(300)
    assert s.classifier.calls[0].context["state"]["deep"] == nested(300)
    assert result.tool_result("pipy-tool-5").structured_content["extra"] == nested(300)


class BrokenMapping(dict):  # type: ignore[type-arg]
    def items(self):  # type: ignore[override]
        raise KeyError("gone")


def test_a_result_mapping_that_fails_to_read_is_malformed() -> None:
    s = setup()
    s.classifier.result = BrokenMapping(answers={}, stopReason="stop", timestamp=1)
    result = classify(s, {"provider": "test", "id": "judge"}, classifier_context())
    assert result.is_error is True
    assert "malformed classifier result" in result.structured_output["errorMessage"]


# -- review round 3 regressions ---------------------------------------------


def nested_lists(depth: int) -> Any:
    value: Any = "leaf"
    for _ in range(depth):
        value = [value]
    return value


# Deep enough to break a recursive copy, shallow enough for the JSON
# encoder: on Python 3.11 the encoder takes about 990 levels and a recursive
# copy fails before 600; from 3.12 the encoder takes 1500 and the copy fails.
DEPTH = 900 if sys.version_info < (3, 12) else 1500


def test_nested_lists_the_json_encoder_accepts_pass_both_ways() -> None:
    s = setup()
    s.classifier.result = {
        "answers": {},
        "stopReason": "stop",
        "timestamp": 1,
        "usage": USAGE,
        "extra": nested_lists(DEPTH),
    }
    context = classifier_context(state={"deep": nested_lists(DEPTH)})
    result = classify(s, {"provider": "test", "id": "judge"}, context)
    assert result.is_error is False
    assert result.usage is not None
    assert result.structured_output["extra"] == nested_lists(DEPTH)
    assert s.classifier.calls[0].context["state"]["deep"] == nested_lists(DEPTH)


class Holder(dict):  # type: ignore[type-arg]
    pass


def test_a_dead_proxy_result_is_malformed_not_raised() -> None:
    holder = Holder(answers={}, stopReason="stop", timestamp=1)
    proxy = weakref.proxy(holder)
    del holder
    s = setup()
    s.classifier.result = proxy
    result = classify(s, {"provider": "test", "id": "judge"}, classifier_context())
    assert result.is_error is True
    assert "malformed classifier result" in result.structured_output["errorMessage"]


def test_a_shared_value_in_a_result_is_copied_twice() -> None:
    s = setup()
    block = {"type": "image", "data": PNG, "mimeType": "image/png"}
    s.images.result = {"output": [block, block], "stopReason": "stop", "timestamp": 1}
    result = generate(
        s,
        {"provider": "test", "id": "painter"},
        {"input": [{"type": "text", "text": "x"}]},
    )
    assert result.is_error is False
    output = result.structured_output["output"]
    assert output == [block, block] and output[0] is not output[1]
