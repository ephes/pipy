"""Public product embedding: existing sync SDK and opt-in async durable API.

``create_product_session`` constructs the full-content native coding lifetime
with an explicitly supplied tool-capable provider. ``open_product_session``
reopens one exact durable native-session file under an explicit workspace. Their
construction-thread APIs support repeated submissions, canonical observation,
idle immutable snapshots, cross-thread cancellation and explicit disposal
without a workflow archive. The new durable factories use one native SQLite
Session/scheduler, admission-only submit, a host commit (``commit``) and
explicit asynchronous resume;
``create_durable_sync_session``/``open_durable_sync_session`` expose that same
session as blocking calls on a private loop thread, and
``open_durable_viewer`` reads a store read-only beside its writer.
``custom_provider_profile`` and ``catalog_provider_profile`` build the profile
of a durable session for the program's own model or one of pipy's catalog.
"""

from __future__ import annotations

# Durable-only callers do not need to initialize the interactive product session.
__lazy_modules__ = (
    "pipy_harness.native.coding.state",
    "pipy_harness.native.mcp.options",
    "pipy_harness.native.session_builtins",
    "pipy_harness.ordinary_start",
    "pipy_harness.product_api",
)

from pipy_harness.durable_product_api import (
    DurableProductSession,
    DurableSubmission,
    create_durable_product_session,
    open_durable_product_session,
)
from pipy_harness.durable_product_host import DurableHostTransaction
from pipy_harness.durable_provider_api import (
    catalog_provider_profile,
    custom_provider_profile,
)
from pipy_harness.durable_sync_api import (
    DurableSyncSession,
    create_durable_sync_session,
    open_durable_sync_session,
)
from pipy_harness.durable_viewer import DurableViewer, open_durable_viewer
from pipy_harness.native.agent import AgentEvent, AgentEventSink
from pipy_harness.native.agent.content import ImageContent, ProductContent
from pipy_harness.native.agent.messages import (
    AgentAssistantMessage,
    AgentToolResultMessage,
    AgentUserMessage,
)
from pipy_harness.native.agent.nested_record import NestedCallEvidence, NestedCallRecord
from pipy_harness.native.agent.tool_details import (
    LEGACY_TOOL_DETAILS_NONE,
    NO_TOOL_DETAILS,
    UNCHANGED_TOOL_DETAILS,
)
from pipy_harness.native.coding.state import CodingSessionResultSnapshot
from pipy_harness.native.durable.agent_settings import HarnessSettings
from pipy_harness.native.durable.generation_backoff import GenerationRetry
from pipy_harness.native.durable.product_compaction import DurableCompaction
from pipy_harness.native.durable.product_values import (
    DurableAdjudication,
    DurableAdmission,
    DurableConfiguration,
    DurableProductError,
    DurableProviderProfile,
    DurableRunResult,
    DurableRunSelection,
    UnsupportedDurableCapability,
)
from pipy_harness.native.durable.records import SubmissionRecord
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.mcp.options import McpOptions
from pipy_harness.native.models import ProviderResult, ProviderToolCall
from pipy_harness.native.provider import ProviderPort
from pipy_harness.native.session_builtins import CodemodeOptions
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult
from pipy_harness.ordinary_start import DurableOrdinaryUnsupported
from pipy_harness.product_api import (
    ProductSession,
    ProductSessionTarget,
    ProductSessionTransitionError,
    ProductSessionTransitionFailure,
    ProductSessionTransitionResult,
    create_product_session,
    open_product_session,
)
from pipy_harness.status import HarnessStatus

__all__ = [
    "NO_TOOL_DETAILS",
    "LEGACY_TOOL_DETAILS_NONE",
    "UNCHANGED_TOOL_DETAILS",
    "NestedCallEvidence",
    "NestedCallRecord",
    "DurableHostTransaction",
    "DurableProductSession",
    "DurableSubmission",
    "DurableSyncSession",
    "SubmissionRecord",
    "DurableAdmission",
    "DurableAdjudication",
    "DurableCompaction",
    "DurableConfiguration",
    "DurableProductError",
    "DurableProviderProfile",
    "DurableRunResult",
    "DurableRunSelection",
    "UnsupportedDurableCapability",
    "DurableOrdinaryUnsupported",
    "HarnessSettings",
    "create_durable_product_session",
    "open_durable_product_session",
    "create_durable_sync_session",
    "open_durable_sync_session",
    "DurableViewer",
    "open_durable_viewer",
    "AgentEvent",
    "AgentEventSink",
    "CodemodeOptions",
    "CodingSessionResultSnapshot",
    "McpOptions",
    "ProductSession",
    "ProductSessionTarget",
    "ProductSessionTransitionError",
    "ProductSessionTransitionFailure",
    "ProductSessionTransitionResult",
    "ProviderPort",
    "create_product_session",
    "open_product_session",
    "AgentAssistantMessage",
    "AgentToolResultMessage",
    "AgentUserMessage",
    "GenerationRetry",
    "HarnessStatus",
    "ImageContent",
    "ProductContent",
    "ProviderResult",
    "ProviderToolCall",
    "ToolDefinition",
    "ToolExecutionResult",
    "ToolRegistration",
    "catalog_provider_profile",
    "custom_provider_profile",
]
