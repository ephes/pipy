"""The durable ``codemode`` tool and ``codemode`` extension (DE35b).

Pi durable 1.5.0 (pin ``f9a26365``) ``codemode/codemode.ts``
(``createCodemodeTool``, ``createCodemodeExtension``): the model writes a
Python script, optionally after Pi's options line
(``// @options: {"max_output_tokens": ..., "timeout_ms": ...}``), and the
script calls the conversation's callable tools as ``tools.<name>(args)``.
The tool is model-only (``callers=("model",)``) and replay-safe; each
script call is a nested call keyed ``c<id>`` and each result is journaled
before the script sees it (``codemode_journal.py``, documents in
``codemode_docs.py``). A rerun after a restart replays the journal
(DE36a), checks the calls it holds against those an earlier attempt
admitted, and goes on live (DE36b). Every attempt ends the call's live
nested calls in the commit that stores its outcome (DE36a2).

Host functions the script calls as globals (``options.globals``, DE38a1)
are declared in the start and journaled with their outcome
(``codemode/host_globals.py``); their names are checked when the tool is
made. With a model catalog (``options.models``, DE38a2) the tool declares
the ``models`` catalog reads before them (``codemode_models.py``); with a
model operations port too (``options.operations``, DE38b5) it declares
``models.classify`` and ``models.generate_images`` after the reads, which
run as hidden children the extension installs with the tool
(``codemode_model_tools.py``).

Nothing installs the extension by default, and importing this module
imports no ``wasmtime``: codemode stays opt-in, and a host without the
runtime gets the sandbox's failure as the script's outcome. See
``docs/specs/2026-12-08-durable-de35-slices.md`` (DE35b).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pipy_harness.native.agent.system_messages import tool_declaration
from pipy_harness.native.agent.tool_details import NO_TOOL_DETAILS
from pipy_harness.native.catalog_types import ModelCatalogPort
from pipy_harness.native.codemode.host_globals import (
    MODEL_CALL_GLOBALS,
    CodemodeGlobal,
    DeclaredGlobal,
    check_globals,
)
from pipy_harness.native.codemode.outcome import ScriptLimits
from pipy_harness.native.codemode.result import DEFAULT_MAX_OUTPUT_TOKENS
from pipy_harness.native.codemode.runtime import CodemodePaths
from pipy_harness.native.codemode.source import (
    CodemodeSourceError,
    parse_codemode_source,
)
from pipy_harness.native.model_operations import ModelOperationsPort
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult
from pipy_harness.native.tools.codemode import CODEMODE_DESCRIPTION

from .codemode_discovery import (
    DEFAULT_CODEMODE_INLINE_BUDGET,
    CodemodeNamespace,
    codemode_section,
    discovery_record,
    section_tools,
)
from .codemode_docs import apply_store_writes, result_blocks, result_text
from .codemode_journal import CodemodeCall, CodemodeCallSetup
from .codemode_model_tools import model_tools
from .codemode_models import catalog_globals
from .prompt import PromptInput, PromptSection
from .registry import Extension

if TYPE_CHECKING:
    from .generation_agent import DurableTool
    from .tool_execution import ToolRegistration

CODEMODE_TOOL_NAME = "codemode"
CODEMODE_EXTENSION = "codemode"
CODEMODE_SECTION = "codemode"
# Pi ``obj({ code: str({ description: "Raw JavaScript source." }) },
# { open: true })`` in Python spelling: no ``additionalProperties``.
CODEMODE_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "properties": {"code": {"type": "string", "description": "Raw Python source."}},
    "required": ["code"],
}
# The open schema is outside pipy's strict subset: held as a foreign one.
CODEMODE_TOOL = ToolDefinition(
    CODEMODE_TOOL_NAME,
    CODEMODE_DESCRIPTION,
    dict(CODEMODE_SCHEMA),
    schema_mode="foreign",
)
# The tool's implementation identity in a recovery catalog (DE24e1); the
# revision is a digest of its model declaration.
IMPLEMENTATION = "pi.codemode.codemode"
_DECLARATION = tool_declaration(CODEMODE_TOOL)
REVISION = hashlib.sha256(
    json.dumps(
        [_DECLARATION.name, _DECLARATION.description, _DECLARATION.parameters_json],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
).hexdigest()


@dataclass(frozen=True, slots=True)
class CodemodeToolOptions:
    """Pi ``CodemodeToolOptions`` without the sandbox object: ``namespaces``
    group tools by name prefix for the section and ``search_tools``;
    ``inline_budget`` is the section's token budget; ``paths`` and
    ``limits`` configure the sandbox (default: the installed runtime and
    pipy's default limits); ``globals`` are host functions scripts call as
    globals (Pi's internal ``globals``, DE38a1); ``models`` is the typed
    model catalog the ``models`` reads answer from (DE38a2; none: no
    ``models`` namespace; DE38c1 binds the host's catalog by default);
    ``operations`` runs the paid calls (DE38b5; with ``models`` it adds
    ``models.classify`` and ``models.generate_images`` and their hidden
    tools; DE38c1 binds the host's port by default)."""

    namespaces: Sequence[CodemodeNamespace] = ()
    inline_budget: float = DEFAULT_CODEMODE_INLINE_BUDGET
    paths: CodemodePaths | None = None
    limits: ScriptLimits | None = None
    globals: Sequence[CodemodeGlobal] = ()
    models: ModelCatalogPort | None = None
    operations: ModelOperationsPort | None = None


def _error(message: str, request: Any, context: Any) -> ToolExecutionResult:
    """Pi's thrown error as its Harness stores it: an error result without
    output and with a ``tool_error`` diagnostic (as ``tool_search``)."""

    context.report_diagnostic(severity="error", message=message, code="tool_error")
    return ToolExecutionResult(
        request.tool_request_id,
        "",
        is_error=True,
        provider_correlation_id=request.provider_correlation_id,
    )


class DurableCodemodeTool:
    """Pi ``createCodemodeTool`` as a native tool port."""

    definition = CODEMODE_TOOL

    def __init__(self, options: CodemodeToolOptions | None = None) -> None:
        self.options = options or CodemodeToolOptions()
        # Taken once and checked before any script starts (``ValueError``):
        # a later change to the options' sequence pins nothing (review
        # round 1). The host's globals may not use the ``models``
        # namespace; the catalog reads come first, as Pi's model globals
        # come before the host's (DE38a2).
        host = tuple(self.options.globals)
        check_globals(item.declaration for item in host)
        models = self.options.models
        catalog = () if models is None else catalog_globals(models)
        self.globals: tuple[CodemodeGlobal, ...] = (*catalog, *host)
        # The pinned declarations (Pi ``execute``'s ``globals``): the reads,
        # the paid calls when the tool can run them (DE38b5), the host's.
        paid = models is not None and self.options.operations is not None
        self.declared: tuple[DeclaredGlobal, ...] = (
            *(item.declaration for item in catalog),
            *(
                (DeclaredGlobal(name, True) for name in MODEL_CALL_GLOBALS)
                if paid
                else ()
            ),
            *(item.declaration for item in host),
        )

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        api = getattr(context, "api", None)
        nested = getattr(context, "nested_tools", None)
        if api is None or nested is None:
            raise RuntimeError("The codemode tool runs only as a durable tool")
        code = request.arguments.get("code")
        if type(code) is not str:
            return _error("code must be a string", request, context)
        try:
            source = parse_codemode_source(code)
        except CodemodeSourceError as error:
            return _error(str(error), request, context)
        options = self.options
        setup = CodemodeCallSetup(
            commit=api.commit,
            execute=nested.execute,
            record=discovery_record(api.agent().callable, tuple(options.namespaces)),
            cancel=context.cancel_event,
            limits=options.limits or ScriptLimits(),
            paths=options.paths,
            call_id=nested.call_id,
            stop=nested.stop,
            fail=api.runtime._scheduler._session.fail,
            env=getattr(context, "env", None),
            globals=self.globals,
            declared=self.declared,
        )
        stored = asyncio.run(
            CodemodeCall(setup).execute(
                source.code,
                timeout_ms=source.timeout_ms,
                max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS
                if source.max_output_tokens is None
                else source.max_output_tokens,
            )
        )
        return ToolExecutionResult(
            request.tool_request_id,
            result_text(stored),
            is_error=stored["isError"] is True,
            provider_correlation_id=request.provider_correlation_id,
            # ``details.calls`` (DE37b) and ``fullOutputPath`` (DE37c);
            # none on an outcome stored before DE37b.
            details=stored.get("details", NO_TOOL_DETAILS),
            blocks=result_blocks(stored),
        )


def codemode_registration(
    options: CodemodeToolOptions | None = None,
) -> ToolRegistration:
    """The tool's replay-safe registration; its receipt applies a
    successful script's store writes (DE37a)."""
    from .tool_execution import ToolRegistration

    return ToolRegistration(
        DurableCodemodeTool(options),
        IMPLEMENTATION,
        REVISION,
        "safe",
        on_receipt=apply_store_writes,
    )


def codemode_tool(options: CodemodeToolOptions | None = None) -> DurableTool:
    """The model-only registry tool that runs its own registration."""
    from .tool_resolution import executable_tool

    return executable_tool(codemode_registration(options), callers=("model",))


def codemode_extension(
    options: CodemodeToolOptions | None = None,
) -> Extension[DurableTool]:
    """Pi ``createCodemodeExtension``: the tool and the ``codemode``
    section listing the tools scripts can call (deferred ones are found
    with ``search_tools``). Install it and select it where the model should
    write scripts; DE38c installs it in the durable host."""

    chosen = options or CodemodeToolOptions()
    tool = codemode_tool(chosen)
    # Pi ``createModelTools``: the paid calls' hidden children (DE38b5).
    hidden = (
        model_tools(chosen.models, chosen.operations)
        if chosen.models is not None and chosen.operations is not None
        else ()
    )

    async def render(input: PromptInput) -> str | None:
        return codemode_section(
            section_tools(input.agent.callable),
            tuple(chosen.namespaces),
            chosen.inline_budget,
        )

    return Extension(
        CODEMODE_EXTENSION,
        tools=(tool, *hidden),
        sections=(PromptSection(CODEMODE_SECTION, render),),
    )


__all__ = [
    "CODEMODE_EXTENSION",
    "CODEMODE_SCHEMA",
    "CODEMODE_SECTION",
    "CODEMODE_TOOL",
    "CODEMODE_TOOL_NAME",
    "IMPLEMENTATION",
    "REVISION",
    "CodemodeToolOptions",
    "DurableCodemodeTool",
    "codemode_extension",
    "codemode_registration",
    "codemode_tool",
]
