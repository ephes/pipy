"""Closed values for the opt-in async durable product facade."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pipy_harness.native.agent.usage import AgentTokenPricing
from pipy_harness.native.auth_store import ProviderAuthRequestConfig
from pipy_harness.native.catalog import NativeModelSpec
from pipy_harness.native.client_identity import ClientIdentity
from pipy_harness.native.http import JsonHTTPClient
from pipy_harness.native.provider_construction import ConstructionOptions

from . import extension_provider
from .agent_settings import SettingsSource
from .completed_values import CompletedSnapshot
from .generation import _capture_generation, _Generation, _generation_definition
from .generation_backoff import DEFAULT_RETRY, GenerationRetry
from .generation_transport import DeferredProvider
from .inspection_values import TaskInspection, _refusal_detail
from .provider_checkpoint import FAMILIES
from .provider_inputs import own_construction_inputs
from .provider_settings import (
    decode_options,
    decode_pricing,
    encode_options,
    encode_pricing,
)
from .records import RecordError, safe_integer
from .recovery_catalog import RecoveryCatalog
from .tasks import Task

if TYPE_CHECKING:
    from .inbox import QueueModes
    from .ownership import StoreGuardHeld


# Fixed, payload-free reasons why imported history cannot seed (DE41).
IMPORTED_UNREADABLE = "its imported history cannot be read"
IMPORTED_UNREPLAYABLE = "its imported branch cannot be replayed"
IMPORTED_UNENCODABLE = "a message of its imported branch has no lossless durable form"
IMPORTED_OPEN_CALL = "its imported branch ends with a tool call that has no result"
IMPORTED_TOOLS = (
    "its imported system messages declare other tools than the store offers"
)
IMPORTED_UNSENDABLE = "its imported branch cannot be sent as a durable request"
IMPORTED_DIFFERENT = "its imported branch gives another request in durable form"
IMPORTED_REASONS = frozenset(
    {
        IMPORTED_UNREADABLE,
        IMPORTED_UNREPLAYABLE,
        IMPORTED_UNENCODABLE,
        IMPORTED_OPEN_CALL,
        IMPORTED_TOOLS,
        IMPORTED_UNSENDABLE,
        IMPORTED_DIFFERENT,
    }
)


class DurableProductError(ValueError):
    """Payload-free product refusal, independent of private transport failures.

    An ``imported_history`` refusal may carry one of :data:`IMPORTED_REASONS`
    in ``reason``; it is part of ``detail``.
    """

    def __init__(
        self,
        code: str = "unavailable",
        *,
        guard: StoreGuardHeld | None = None,
        reason: str | None = None,
    ) -> None:
        allowed = {
            "unavailable",
            "closed",
            "wrong_loop",
            "reentrant",
            "incompatible",
            "uninitialized_product",
            "already_admitted",
            "no_input",
            "not_found",
            "profile_required",
            "selection_required",
            "foreign_live_task",
            "successor_exists",
            "invalid_request",
            "busy",
            "idle",
            "store_guard_held",
            "stale",
            "conflict",
            "not_supported",
            "receipt_held_needs_repair",
            "retained_control",
            "staged_import",
            "imported_history",
            "recovery_required",
            "read_only",
        }
        self.code = code if type(code) is str and code in allowed else "unavailable"
        self.reason = (
            reason
            if self.code == "imported_history" and reason in IMPORTED_REASONS
            else None
        )
        self.detail = _refusal_detail(self.code, guard)
        if self.reason is not None:
            self.detail = f"{self.detail}: {self.reason}"
        super().__init__("Durable product unavailable: " + self.detail)


class UnsupportedDurableCapability(DurableProductError):
    def __init__(self) -> None:
        super().__init__("incompatible")


def refuse_options(unsupported: dict[str, object]) -> None:
    """Refuse options a method takes only to name them."""
    if unsupported:
        raise UnsupportedDurableCapability


def product_task_id(value: object) -> int:
    try:
        return safe_integer(value)
    except RecordError:
        raise DurableProductError("invalid_request") from None


@dataclass(frozen=True, slots=True)
class DurableAdmission:
    conversation_id: int
    entry_id: int | None
    generation_task_id: int | None
    submission_id: int


@dataclass(frozen=True, slots=True)
class DurableAdjudication:
    """A committed decision acknowledgement, not a completion result."""

    task_id: int
    decision: str

    def __post_init__(self) -> None:
        product_task_id(self.task_id)
        if type(self.decision) is not str or self.decision not in (
            "interrupted",
            "receipt",
            "applied",
            "not_applied",
        ):
            raise DurableProductError("incompatible")

    def to_tree(self) -> dict[str, int | str]:
        return {"task_id": self.task_id, "decision": self.decision}


@dataclass(frozen=True, slots=True)
class DurableRunSelection:
    task_id: int
    resolution_nonce: str

    def __post_init__(self) -> None:
        import re

        product_task_id(self.task_id)
        if (
            type(self.resolution_nonce) is not str
            or re.fullmatch("[0-9a-f]{32}", self.resolution_nonce) is None
        ):
            raise DurableProductError("invalid_request")


@dataclass(frozen=True, slots=True)
class DurableConfiguration:
    """The effective configuration of a product session (DE43c5): the
    header's selection, the stored settings over the host's."""

    provider: str
    model: str
    thinking: str
    steering_mode: str
    follow_up_mode: str
    auto_compaction: bool
    auto_retry: bool


@dataclass(frozen=True, slots=True, repr=False)
class DurableRunResult:
    task_id: int
    status: str
    inspection: TaskInspection
    completed: CompletedSnapshot


@dataclass(frozen=True, slots=True, init=False, repr=False)
class DurableProviderProfile:
    """Explicit owned current native construction authority; never persisted.

    Full private target/default/material binding occurs at first prepare. A
    reopened unprepared run therefore requires explicit current authority.
    """

    _definition: Task[Any, Any, Any] = field(repr=False)
    _driver: _Generation = field(repr=False)
    _selection: tuple[str, str, str] = field(repr=False)

    def __init__(
        self,
        spec: NativeModelSpec,
        *,
        auth_path: Path,
        env: Mapping[str, str],
        runtime_api_key: str | None = None,
        config: ProviderAuthRequestConfig | None = None,
        thinking: str | None = None,
        options: ConstructionOptions | None = None,
        pricing: AgentTokenPricing | None = None,
        http_client: JsonHTTPClient | None = None,
        identity: ClientIdentity | None = None,
        retry: GenerationRetry = DEFAULT_RETRY,
        deferred: DeferredProvider | None = None,
        block_images: bool | Callable[[], bool] = False,
    ) -> None:
        try:
            spec, config, environment = own_construction_inputs(spec, config, env)
            if (
                not spec.provider_name
                or not spec.model_id
                or spec.api not in FAMILIES
                and spec.api != extension_provider.API
                # An extension's factory takes no key, client or auth.
                or spec.api == extension_provider.API
                and any(v is not None for v in (runtime_api_key, http_client, config))
                or type(auth_path) is not type(Path())
                or not auth_path.is_absolute()
                or runtime_api_key is not None
                and type(runtime_api_key) is not str
                or thinking is not None
                and type(thinking) is not str
            ):
                raise DurableProductError("incompatible")
            driver = _capture_generation(
                spec,
                auth_path=auth_path,
                env=environment,
                runtime_api_key=runtime_api_key,
                config=config,
                thinking=thinking,
                options=decode_options(
                    encode_options(options or ConstructionOptions())
                ),
                pricing=decode_pricing(encode_pricing(pricing)),
                http_client=http_client,
                identity=identity,
                retry=retry,
                deferred=deferred,
                block_images=block_images,
            )
        except Exception:  # noqa: BLE001 - never expose construction inputs
            raise UnsupportedDurableCapability from None
        object.__setattr__(self, "_driver", driver)
        object.__setattr__(self, "_definition", _generation_definition(driver))
        object.__setattr__(
            self, "_selection", (spec.provider_name, spec.model_id, spec.api)
        )

    @property
    def _unbound(self) -> bool:
        """An extension provider's model no catalog binds (DE44zd): the
        ordinary routes bind it to an activated extension's provider; any
        other use refuses before a write."""
        spec = self._driver.spec
        return (
            spec.api == extension_provider.API
            and extension_provider.bound(spec) is None
        )

    def _bound_definition(
        self,
        catalog: RecoveryCatalog,
        queue_modes: tuple[str, str] = ("one-at-a-time", "one-at-a-time"),
        after_failed_run: str = "keep",
        *,
        agent: bool = False,
        thinking_source: Callable[[], str | None] | None = None,
        retry_source: Callable[[], bool | None] | None = None,
    ) -> Task[Any, Any, Any]:
        return _generation_definition(
            replace(
                self._driver,
                catalog=catalog,
                queue_modes=queue_modes,
                after_failed_run=after_failed_run,
                agent=agent,
                thinking_source=thinking_source,
                retry_source=retry_source,
            )
        )

    def _compaction_definition(
        self,
        settings: SettingsSource,
        queue_modes: QueueModes = ("one-at-a-time", "one-at-a-time"),
    ) -> Task[Any, Any, Any]:
        """The ``pi.compaction`` definition over the captured generation
        inputs (DE29h): it summarizes with the profile's model, reads its
        policy from ``settings`` and drains with the product's queue modes."""
        from .compaction_task import define_compaction

        driver = self._driver
        return define_compaction(
            driver.spec,
            auth_path=driver.auth_path,
            env=driver.env,
            runtime_api_key=driver.runtime_api_key,
            config=driver.config,
            thinking=driver.thinking,
            options=driver.options,
            pricing=driver.pricing,
            http_client=driver.http_client,
            identity=driver.identity,
            settings=settings,
            queue_modes=queue_modes,
            credentials=driver.credentials,
        )

    def _blocking_images(self, blocked: Callable[[], bool]) -> DurableProviderProfile:
        """This profile, also blocking images when ``blocked()`` says so at a
        dispatch (DE44m: the ordinary SDK reads ``images.blockImages`` from
        its settings at each request). A non-bool value faults the dispatch
        as the profile's own getter does."""
        own = self._driver.block_images

        def either() -> bool:
            value = own if type(own) is bool else own()
            return value if value is not False else blocked()

        driver = replace(self._driver, block_images=either)
        copy = object.__new__(DurableProviderProfile)
        object.__setattr__(copy, "_driver", driver)
        object.__setattr__(copy, "_definition", _generation_definition(driver))
        object.__setattr__(copy, "_selection", self._selection)
        return copy

    def _agent_definition(self, agent: bool) -> Task[Any, Any, Any]:
        """The unbound definition inspection compares, reading an agent
        when the product has an agent source (DE25c)."""
        if not agent:
            return self._definition
        return _generation_definition(replace(self._driver, agent=True))
