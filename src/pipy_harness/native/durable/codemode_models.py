"""The ``models`` catalog reads of durable codemode scripts (DE38a2).

Pi durable 1.5.0 (pin ``f9a26365``) ``src/codemode/models.ts``
(``CATALOG_GLOBALS``, ``catalogCall``, ``toModelInfo``, ``describeValue``)
and ``src/codemode/codemode.ts`` (``callGlobal``), in Python spelling
(DE38 decision 5):

- ``models.get_models_of_type(type, provider=None)``,
  ``models.get_available_of_type(type, provider=None)`` and
  ``models.get_model_of_type(type, provider, id)`` are declared globals of
  the ``models`` namespace with spread arguments
  (:data:`~pipy_harness.native.codemode.host_globals.CATALOG_GLOBALS`). The
  durable tool declares them, after the discovery helpers and before the
  host's globals, when its options carry a catalog
  (``CodemodeToolOptions.models``).
- Each call is the generic global path of DE38a1: the start pins the
  declarations, never the catalog; a live call reads the catalog as it is
  then (:class:`~pipy_harness.native.catalog_types.ModelCatalogPort`) and
  the answer is journaled before the script sees it; a replay answers from
  the journal; a read after the catch-up may see a changed catalog.
- ``type`` is ``"chat"``, ``"image"`` or ``"classifier"``; ``provider``
  is a string or ``None``; a lookup takes the provider and the id as two
  strings and answers ``None`` on a miss. Anything else raises
  ``ValueError`` in the script with Pi's text in Python spelling.
- Answers are the public rows of
  :func:`~pipy_harness.native.catalog_types.public_model_info`; an
  availability read honours the call's cancellation.

See ``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38a2).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from functools import partial
from typing import Any

from pipy_harness.native.catalog_types import (
    MODEL_TYPES,
    ModelCatalogPort,
    ModelType,
    public_model_info,
)
from pipy_harness.native.codemode.host_globals import (
    CATALOG_GLOBALS,
    CodemodeGlobal,
    GlobalCall,
)

GET_MODELS_OF_TYPE, GET_AVAILABLE_OF_TYPE, GET_MODEL_OF_TYPE = CATALOG_GLOBALS
_ABSENT = object()


def describe_value(value: Any) -> str:
    """A script value in an error message (Pi ``describeValue``):
    ``None``, ``a string``, ``an empty list``, or a dict's keys."""

    if value is None or value is _ABSENT:
        return "None"
    if isinstance(value, list):
        return "a list" if value else "an empty list"
    if isinstance(value, dict):
        if not value:
            return "{}"
        keys = [str(key) for key in value]
        more = ", ..." if len(keys) > 6 else ""
        return "{ " + ", ".join(keys[:6]) + more + " }"
    if isinstance(value, str):
        return "a string"
    name = type(value).__name__
    return f"{'an' if name[0] in 'aeiou' else 'a'} {name}"


def _model_type(value: Any) -> ModelType:
    if isinstance(value, str) and value in MODEL_TYPES:
        return value
    shown = (
        json.dumps(value, ensure_ascii=False)
        if isinstance(value, str)
        else describe_value(value)
    )
    raise ValueError(
        f'Unknown model type {shown}. Use "chat", "image", or "classifier".'
    )


def _provider(value: Any) -> str | None:
    if value is None or value is _ABSENT:
        return None
    if not isinstance(value, str):
        raise ValueError("provider must be a string")
    return value


def catalog_call(
    name: str, args: Sequence[Any], models: ModelCatalogPort, cancel: Any
) -> Any:
    """What a script's call of the catalog global ``name`` with the
    positional list ``args`` answers (Pi ``catalogCall``)."""

    given = list(args)
    type_, provider, model_id = (given + [_ABSENT] * 3)[:3]
    if name == GET_MODELS_OF_TYPE:
        rows = models.models_of_type(_model_type(type_), _provider(provider))
        return [public_model_info(row) for row in rows]
    if name == GET_AVAILABLE_OF_TYPE:
        rows = models.available_of_type(
            _model_type(type_), _provider(provider), cancel=cancel
        )
        return [public_model_info(row) for row in rows]
    if name != GET_MODEL_OF_TYPE:
        raise ValueError(f"Unknown global {name}")
    if not isinstance(provider, str) or not isinstance(model_id, str):
        described = ", ".join(describe_value(value) for value in given)
        raise ValueError(
            f"{GET_MODEL_OF_TYPE}(type, provider, id) expects three strings, "
            f"got ({described}). The provider and the id are separate "
            f"arguments, for example {GET_MODEL_OF_TYPE}"
            '("classifier", "typesafe", "jev-latest").'
        )
    row = models.model_of_type(_model_type(type_), provider, model_id)
    return None if row is None else public_model_info(row)


def _execute(name: str, models: ModelCatalogPort, args: Any, call: GlobalCall) -> Any:
    return catalog_call(name, args, models, call.cancel)


def catalog_globals(models: ModelCatalogPort) -> tuple[CodemodeGlobal, ...]:
    """The three catalog reads as declared globals over ``models``."""

    return tuple(
        CodemodeGlobal(name, partial(_execute, name, models), spread=True)
        for name in CATALOG_GLOBALS
    )


__all__ = [
    "GET_AVAILABLE_OF_TYPE",
    "GET_MODELS_OF_TYPE",
    "GET_MODEL_OF_TYPE",
    "catalog_call",
    "catalog_globals",
    "describe_value",
]
