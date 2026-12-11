"""The typed host port for the two paid model operations (DE38b1).

Pi pi-ai (pin ``f9a26365``) ``src/models.ts`` (``Models.classify``,
``Models.generateImages``, ``Provider.classify``,
``Provider.generateImages``) and ``src/utils/model-operations.ts``
(``assertClassifierModel``, ``assertImageModel``,
``assertClassifierInputSupported``, ``classifierErrorResult``,
``imageErrorResult``):

- :class:`ModelOperations` is the port. It takes a **trusted** catalog row
  (``catalog_types.NativeClassifierModelSpec`` or
  ``NativeImageModelSpec``; the caller resolved it by provider and id),
  a context the caller checked, and :class:`ModelCallOptions` (the call's
  cancellation and telemetry), and hands them to the provider's injected
  implementation (:class:`ClassifierImplementation`,
  :class:`ImageImplementation`; DE38b2/b3 add the native OpenRouter
  transports, tests inject fakes).
- It **never raises** for an ordinary failure, as Pi's ``Models`` never
  rejects: a row of the wrong type, classifier images for a text-only
  model, a provider without the operation, a provider without configured
  auth, a call already cancelled, an exception of the transport and a
  malformed provider result all become an error result in Pi's shape
  (``stopReason`` ``"error"``, or ``"aborted"`` once the call was
  cancelled, with ``errorMessage``, empty ``answers``/``output`` and the
  clock's millisecond ``timestamp``); none of the first five reaches a
  transport.
- A provider's result is checked and detached before it is returned: a
  JSON object (string keys, finite numbers) with ``stopReason``
  ``stop``/``error``/``aborted``,
  ``answers`` (an object) or ``output`` (a list), a numeric
  ``timestamp``, an optional string ``errorMessage`` and an optional Pi
  ``Usage`` (``agent.usage_json``). The transport gets a detached plain
  copy of the context (dicts and lists, whatever mappings the caller
  passed), so it cannot change the caller's; the call's ``cancel`` is
  checked after that copy, right before the transport.
- The port checks that the provider has configured auth (Pi ``applyAuth``'s
  ``Provider is not configured``); resolving the credential itself is the
  transport's, from the host's auth (b2/b3), never from the script.

See ``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38b1).
"""

from __future__ import annotations

import json
import math
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol

from pipy_harness.native.agent.usage_json import usage_from_json
from pipy_harness.native.catalog_types import (
    NativeClassifierModelSpec,
    NativeImageModelSpec,
)

if TYPE_CHECKING:
    from pipy_harness.native.telemetry import TelemetryContext

STOP_REASONS: Final[tuple[str, ...]] = ("stop", "error", "aborted")

Operation = Literal["classifier", "image"]


@dataclass(frozen=True, slots=True)
class ModelCallOptions:
    """What a model call passes to its provider (Pi ``{signal,
    telemetry}``): ``cancel`` is set once the call should stop."""

    cancel: threading.Event | None = None
    telemetry: TelemetryContext | None = None


class ClassifierImplementation(Protocol):
    """A provider's classifier transport (Pi ``ProviderClassifier``). It
    returns a Pi ``ClassifierResult`` as JSON; an exception is turned into
    an error result."""

    def classify(
        self,
        model: NativeClassifierModelSpec,
        context: dict[str, Any],
        options: ModelCallOptions,
    ) -> Any: ...


class ImageImplementation(Protocol):
    """A provider's image-generation transport (Pi ``ProviderImages``). It
    returns a Pi ``AssistantImages`` as JSON."""

    def generate_images(
        self,
        model: NativeImageModelSpec,
        context: dict[str, Any],
        options: ModelCallOptions,
    ) -> Any: ...


class ModelOperationsPort(Protocol):
    """The two paid operations codemode's hidden children call (Pi
    ``Models.classify`` and ``Models.generateImages``); neither raises
    for an ordinary failure."""

    def classify(
        self,
        model: NativeClassifierModelSpec,
        context: Mapping[str, Any],
        options: ModelCallOptions,
    ) -> dict[str, Any]: ...

    def generate_images(
        self,
        model: NativeImageModelSpec,
        context: Mapping[str, Any],
        options: ModelCallOptions,
    ) -> dict[str, Any]: ...


class _Refused(Exception):
    """A failure the port reports as an error result."""


class _Malformed(Exception):
    """A provider result that does not have Pi's shape."""


def _now_ms() -> int:
    return int(time.time() * 1000)


@dataclass(frozen=True, slots=True)
class ModelOperations:
    """The port over injected per-provider implementations, keyed by the
    provider name (Pi ``Provider.classify``/``generateImages``; a
    provider that serves several APIs dispatches on ``model.api``
    itself)."""

    provider_configured: Callable[[str], bool]
    classifiers: Mapping[str, ClassifierImplementation] = field(default_factory=dict)
    images: Mapping[str, ImageImplementation] = field(default_factory=dict)
    clock: Callable[[], int] = _now_ms

    def classify(
        self,
        model: NativeClassifierModelSpec,
        context: Mapping[str, Any],
        options: ModelCallOptions,
    ) -> dict[str, Any]:
        def run() -> Any:
            if not isinstance(model, NativeClassifierModelSpec):
                raise _Refused(f"Model {_ref(model)} is not a classifier model")
            if context.get("images") and "image" not in model.input:
                raise _Refused(f"Model {_ref(model)} does not accept image input")
            implementation = self.classifiers.get(model.provider_name)
            if implementation is None:
                raise _Refused(
                    f"Provider {model.provider_name} does not support classification"
                )
            detached = _plain(context)
            self._ready(model.provider_name, options)
            return implementation.classify(model, detached, options)

        return self._call("classifier", model, run, options)

    def generate_images(
        self,
        model: NativeImageModelSpec,
        context: Mapping[str, Any],
        options: ModelCallOptions,
    ) -> dict[str, Any]:
        def run() -> Any:
            if not isinstance(model, NativeImageModelSpec):
                raise _Refused(f"Model {_ref(model)} is not an image model")
            implementation = self.images.get(model.provider_name)
            if implementation is None:
                raise _Refused(
                    f"Provider {model.provider_name} does not support image generation"
                )
            detached = _plain(context)
            self._ready(model.provider_name, options)
            return implementation.generate_images(model, detached, options)

        return self._call("image", model, run, options)

    def _ready(self, provider: str, options: ModelCallOptions) -> None:
        if not self.provider_configured(provider):
            raise _Refused(f"Provider is not configured: {provider}")
        if _cancelled(options):
            raise _Refused("The model call was cancelled")

    def _call(
        self,
        operation: Operation,
        model: Any,
        run: Callable[[], Any],
        options: ModelCallOptions,
    ) -> dict[str, Any]:
        try:
            returned = run()
        except Exception as error:  # noqa: BLE001 - Pi: the operation never rejects
            return self._error(operation, model, _message(error), options)
        try:
            return _checked(operation, returned)
        except _Malformed as error:
            provider = getattr(model, "provider_name", "?")
            return self._error(
                operation,
                model,
                f"Provider {provider} returned a malformed {operation} result: {error}",
                options,
            )

    def _error(
        self,
        operation: Operation,
        model: Any,
        message: str,
        options: ModelCallOptions,
    ) -> dict[str, Any]:
        result: dict[str, Any] = {
            "api": getattr(model, "api", None),
            "provider": getattr(model, "provider_name", None),
            "model": getattr(model, "model_id", None),
        }
        result["answers" if operation == "classifier" else "output"] = (
            {} if operation == "classifier" else []
        )
        result["stopReason"] = "aborted" if _cancelled(options) else "error"
        result["errorMessage"] = message
        result["timestamp"] = self.clock()
        return result


def _ref(model: Any) -> str:
    return f"{getattr(model, 'provider_name', '?')}/{getattr(model, 'model_id', '?')}"


def _cancelled(options: ModelCallOptions) -> bool:
    return options.cancel is not None and options.cancel.is_set()


def _message(error: BaseException) -> str:
    try:
        text = str.__str__(str(error))
        if text:
            return text
    except Exception:  # noqa: BLE001 - an unprintable error keeps its type name
        pass
    return type(error).__name__


class _NotJson(ValueError):
    pass


def _plain(value: Any) -> Any:
    """A new plain JSON value equal to ``value``: mappings with string keys
    become dicts, lists and tuples lists; finite numbers, strings, bools
    and ``None`` stay, and the copy must encode as JSON (an integer too
    long for the encoder fails). Anything else (a non-string key, NaN,
    another type) raises; so does whatever the value's own methods raise
    while it is read (review round 2)."""

    plain = _copy(value)
    json.dumps(plain, allow_nan=False)
    return plain


def _copy(value: Any) -> Any:
    if value is None or type(value) in (str, int, bool):
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise _NotJson("a number that is not finite")
        return value
    if isinstance(value, Mapping):
        plain: dict[str, Any] = {}
        for key, item in value.items():
            if type(key) is not str:
                raise _NotJson(f"a non-string key {type(key).__name__}")
            plain[key] = _copy(item)
        return plain
    if isinstance(value, (list, tuple)):
        return [_copy(item) for item in value]
    raise _NotJson(f"a value of type {type(value).__name__}")


def _shape_problem(operation: Operation, result: dict[str, Any]) -> str | None:
    if result.get("stopReason") not in STOP_REASONS:
        return "stopReason must be stop, error or aborted"
    if operation == "classifier":
        if not isinstance(result.get("answers"), dict):
            return "answers must be an object"
    elif not isinstance(result.get("output"), list):
        return "output must be a list"
    stamp = result.get("timestamp")
    if isinstance(stamp, bool) or not isinstance(stamp, (int, float)):
        return "timestamp must be a number"
    if "errorMessage" in result and not isinstance(result["errorMessage"], str):
        return "errorMessage must be a string"
    if result.get("usage") is not None:
        try:
            usage_from_json(result["usage"])
        except (ValueError, TypeError, OverflowError) as error:
            return f"usage: {error}"
    return None


def _checked(operation: Operation, returned: Any) -> dict[str, Any]:
    """The provider's result as a detached JSON object of Pi's shape."""

    if not isinstance(returned, Mapping):
        raise _Malformed("not an object")
    try:
        result: dict[str, Any] = _plain(returned)
    except Exception as error:  # noqa: BLE001 - any failure to read it is malformed
        raise _Malformed(f"not JSON ({_message(error)})") from None
    problem = _shape_problem(operation, result)
    if problem is not None:
        raise _Malformed(problem)
    return result


__all__ = [
    "STOP_REASONS",
    "ClassifierImplementation",
    "ImageImplementation",
    "ModelCallOptions",
    "ModelOperations",
    "ModelOperationsPort",
]
