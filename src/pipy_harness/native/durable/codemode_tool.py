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

The durable hosts install the extension where the ordinary session
registers code mode (DE38c1, ``pipy_harness.durable_codemode``); with the
``models`` functions the tool's description names them (Pi
``codemodeDescription``). Importing this module imports no ``wasmtime``;
a runtime that fails after the host's probe gives the sandbox's failure
as the script's outcome. See ``docs/specs/2026-12-08-durable-de35-slices.md``
(DE35b) and ``docs/specs/2026-12-09-durable-de38-slices.md`` (DE38c1).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from pipy_harness.native.agent.system_messages import tool_declaration
from pipy_harness.native.agent.tool_details import NO_TOOL_DETAILS
from pipy_harness.native.catalog_types import ModelCatalogPort
from pipy_harness.native.codemode.host_globals import (
    API_GLOBAL,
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
from pipy_harness.native.tools.base import (
    ToolDefinition,
    ToolExecutionResult,
    ToolPort,
)

from .codemode_api import (
    DEFAULT_INLINE_BUDGET,
    answer_api,
    codemode_section,
    script_catalog,
)
from .codemode_discovery import (
    CodemodeNamespace,
    discovery_record,
    section_tools,
)
from .codemode_docs import apply_store_writes, result_blocks, result_text
from .codemode_journal import CodemodeCall, CodemodeCallSetup, ScriptPark
from .codemode_model_tools import MAX_CONCURRENT_MODEL_CALLS, model_tools
from .codemode_models import catalog_globals
from .pending_tools import pending_namespaces
from .prompt import PromptInput, PromptSection
from .registry import Extension
from .tool_parks import ToolPark

if TYPE_CHECKING:
    from .generation_agent import DurableTool
    from .tool_execution import ToolRegistration

CODEMODE_TOOL_NAME = "codemode"
# The text a script got from a schema-less tool was cut (Pi 1.8).
NESTED_OUTPUT_TRUNCATED = "nested_output_truncated"
CODEMODE_EXTENSION = "codemode"
CODEMODE_SECTION = "codemode"
# Pi ``obj({ code: str({ description: "Raw JavaScript source." }) },
# { open: true })`` in Python spelling: no ``additionalProperties``.
CODEMODE_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "properties": {"code": {"type": "string", "description": "Raw Python source."}},
    "required": ["code"],
}
# Pi ``CODEMODE_DESCRIPTION`` (1.9) for Python scripts: the environment and
# ``api()``, the same for every conversation. What the tools are is the
# section's and ``api()``'s to say.
DESCRIPTION = "\n".join(
    (
        "Run a Python script in a sandbox. Tools are `tools.<name>(args)`: the tools you are offered, and the tools and namespaces in the `codemode` section. A call returns text, or a JSON value for a tool with an output type, and raises `ToolError` on failure, unless a tool with an output type returns a value reporting it (check its fields). `tools.<name>.submit(args)` starts a call and returns at once; its `.result()` returns or raises as the call would, so calls submitted together run at the same time. Calls still running when the script ends are cancelled. Only what you `text()` or `print()` comes back, so filter, join and count inside the script. The sandbox is an isolated Python 3.14 without files, network, processes or threads: reach them through tools.",
        'Before first use, `text(api(...))` shows APIs: a namespace (signatures, or its tool names when it is large), tools by name (with their whole documentation), or `{"query": "what you want to do", "namespace": ...}` to search (`namespace` optional). Ask for everything you need in one call; "…" marks text cut short.',
        'Also: `image(data_url_or_image_block)`, `store(key, value)`/`load(key)` across calls, and an optional first line `// @options: {"max_output_tokens": 10000, "timeout_ms": 60000}`. `read` returns a file\'s text as a string: use `splitlines()`, decode JSON only where the text is JSON, and follow a notice that more of the file follows.',
    )
)
# The open schema is outside pipy's strict subset: held as a foreign one.
CODEMODE_TOOL = ToolDefinition(
    CODEMODE_TOOL_NAME,
    DESCRIPTION,
    dict(CODEMODE_SCHEMA),
    schema_mode="foreign",
)
# Pi ``MODELS_DESCRIPTION`` in Python spelling: the ``models`` functions,
# part of the tool's description when scripts have them (DE38c1).
MODELS_DESCRIPTION = "\n".join(
    (
        "`models` (each function also has `.submit(...)`, like a tool):",
        '- `models.get_models_of_type(type, provider=None)`, `models.get_available_of_type(type, provider=None)` (configured auth only), `models.get_model_of_type(type, provider, id)`: the catalog; `type` is "chat", "image", or "classifier".',
        '- `models.classify(model, {"state": {...}, "images": [{"type": "image", "data", "mimeType"}] (optional), "questions": {<id>: {"type": "choice", "instructions", "criteria": {<label>: <meaning>}} | {"type": "score", "instructions", "criteria": [<lowest level>, ..., <highest level>]} | {"type": "bool", "instructions", "criteria": {"true": <meaning>, "false": <meaning>}}}})` returns `{"answers": {<id>: ...}, "stopReason", "errorMessage" (optional), "usage" (optional)}`.',
        '- `models.generate_images(model, {"input": [{"type": "text", "text": <prompt>}, ...optional {"type": "image", "data", "mimeType"}]})` returns `{"output": [image blocks], "stopReason", "errorMessage" (optional), "usage" (optional)}`; show each image with `image(block)`.',
        f"At most {MAX_CONCURRENT_MODEL_CALLS} classify/generate_images calls run at once; more wait.",
    )
)
# With the ``models`` functions: the description Pi gives with
# ``models !== false``.
CODEMODE_MODELS_TOOL = ToolDefinition(
    CODEMODE_TOOL_NAME,
    f"{DESCRIPTION}\n\n{MODELS_DESCRIPTION}",
    dict(CODEMODE_SCHEMA),
    schema_mode="foreign",
)


def _revision(definition: ToolDefinition) -> str:
    declaration = tool_declaration(definition)
    return hashlib.sha256(
        json.dumps(
            [declaration.name, declaration.description, declaration.parameters_json],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


# The tool's implementation identity in a recovery catalog (DE24e1); the
# revision is a digest of its model declaration, so the tool with and
# without the ``models`` functions has two.
IMPLEMENTATION = "pi.codemode.codemode"
REVISION = _revision(CODEMODE_TOOL)
MODELS_REVISION = _revision(CODEMODE_MODELS_TOOL)


@dataclass(frozen=True, slots=True)
class CodemodeToolOptions:
    """Pi ``CodemodeToolOptions`` without the sandbox object: ``namespaces``
    group tools by name prefix for the section, ``api`` and ``search_tools``;
    ``inline_budget`` is the section's token budget for declarations and
    ``inline`` names tools it always declares; ``paths`` and
    ``limits`` configure the sandbox (default: the installed runtime and
    pipy's default limits); ``globals`` are host functions scripts call as
    globals (Pi's internal ``globals``, DE38a1); ``models`` is the typed
    model catalog the ``models`` reads answer from (DE38a2; none: no
    ``models`` namespace); ``operations`` runs the paid calls (DE38b5; with
    ``models`` it adds ``models.classify`` and ``models.generate_images``
    and their hidden tools). The durable hosts bind the host's catalog and
    port unless their choice turns ``models`` off (DE38c1)."""

    namespaces: Sequence[CodemodeNamespace] = ()
    inline_budget: float = DEFAULT_INLINE_BUDGET
    inline: frozenset[str] = frozenset()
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
    """Pi ``createCodemodeTool`` as a native tool port; its description
    names the ``models`` functions when scripts have them (Pi
    ``codemodeDescription(models)``, DE38c1)."""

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
        self.definition = CODEMODE_MODELS_TOOL if paid else CODEMODE_TOOL
        # ``api`` first; it answers from the call's own agent (``invoke``).
        self.declared: tuple[DeclaredGlobal, ...] = (
            DeclaredGlobal(API_GLOBAL, True),
            *(item.declaration for item in catalog),
            *(
                (DeclaredGlobal(name, True) for name in MODEL_CALL_GLOBALS)
                if paid
                else ()
            ),
            *(item.declaration for item in host),
        )

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult | ToolPark:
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
        # Without the tools the answered request withheld (DE44ze).
        withheld: frozenset[str] = getattr(nested, "withheld", frozenset())
        agent = api.agent()
        tools = tuple(t for t in agent.callable if t.name not in withheld)
        pending = pending_namespaces(agent.extensions)
        catalog = script_catalog(tools, options.namespaces, pending)
        setup = CodemodeCallSetup(
            commit=api.commit,
            execute=nested.execute,
            record=discovery_record(tools, tuple(options.namespaces), pending),
            cancel=context.cancel_event,
            limits=options.limits or ScriptLimits(),
            paths=options.paths,
            call_id=nested.call_id,
            stop=nested.stop,
            fail=api.runtime._scheduler._session.fail,
            env=getattr(context, "env", None),
            globals=(
                CodemodeGlobal(
                    API_GLOBAL, lambda args, _call: answer_api(catalog, args), True
                ),
                *self.globals,
            ),
            declared=self.declared,
            parked=nested.parked,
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
        # Nothing waits for its nested calls any more: they go on while the
        # call is parked, or were ended with its outcome.
        nested.leave()
        if isinstance(stored, ScriptPark):
            return ToolPark(on=stored.on, policy="any", _deadline=stored.deadline)
        for message in stored.get("diagnostics", ()):
            context.report_diagnostic(
                severity="warning", message=message, code=NESTED_OUTPUT_TRUNCATED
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

    tool = DurableCodemodeTool(options)
    return ToolRegistration(
        cast("ToolPort", tool),  # it may park, which no port declares
        IMPLEMENTATION,
        MODELS_REVISION if tool.definition is CODEMODE_MODELS_TOOL else REVISION,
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
    section naming the tools and namespaces scripts can call (``api()``
    shows them, and finds deferred ones). Install it and select it where the model should
    write scripts; the durable hosts install it (DE38c1,
    ``durable_codemode``)."""

    chosen = options or CodemodeToolOptions()
    tool = codemode_tool(chosen)
    # Pi ``createModelTools``: the paid calls' hidden children (DE38b5).
    hidden = (
        model_tools(chosen.models, chosen.operations)
        if chosen.models is not None and chosen.operations is not None
        else ()
    )

    async def render(input: PromptInput) -> str | None:
        tools = section_tools(input.agent.callable)
        # Deferred tools count: ``api()`` finds them.
        catalog = script_catalog(
            input.agent.callable,
            chosen.namespaces,
            pending_namespaces(input.agent.extensions),
        )
        connecting = {n.name for n in catalog.namespaces if catalog.connecting(n)}
        # The model knows the tools it is offered, but not what they return
        # to a script.
        known = {tool.name for tool in input.agent.tools}
        return codemode_section(
            tuple(tool for tool in tools if tool.name not in known),
            tuple(
                each
                for each in catalog.namespaces
                if each.name in connecting or catalog.of(each)
            ),
            chosen.inline_budget,
            tuple(tool for tool in tools if tool.name in known),
            chosen.inline,
            connecting,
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
    "CODEMODE_MODELS_TOOL",
    "DESCRIPTION",
    "IMPLEMENTATION",
    "MODELS_DESCRIPTION",
    "MODELS_REVISION",
    "REVISION",
    "CodemodeToolOptions",
    "DurableCodemodeTool",
    "codemode_extension",
    "codemode_registration",
    "codemode_tool",
]
