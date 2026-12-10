"""Content-free durable observations. Callers pass their context explicitly."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import Any, TypeVar, cast

from ..telemetry import (
    NOOP_TELEMETRY_CONTEXT,
    SpanAttributes,
    SpanLink,
    SpanOptions,
    SpanStatus,
    TelemetryContext,
    TelemetrySpan,
    create_typed_metrics,
)
from .codec import OwnedJson
from .records import SubmissionRecord, carrier, safe_integer
from .reports import OnReport, Report, safe_report
from .storage import StorageWrite
from .telemetry_schema import DURABLE_TELEMETRY_SCHEMA

T = TypeVar("T")
INHERIT_TRACE = object()
_ENTRY_KINDS = frozenset(
    {
        "pi.user",
        "pi.assistant",
        "pi.tool-result",
        "pi.system",
        "pi.reset",
        "pi.compaction",
        "pipy.legacy.context",
    }
)


@dataclass(frozen=True)
class Admission:
    id: int
    status: str

    @classmethod
    def from_record(cls, row: SubmissionRecord) -> Admission:
        status = row.to_tree()["status"]
        return cls(row.id, "done" if status == "unanswered" else cast(str, status))


def _event(ctx: TelemetryContext, name: str, attributes: SpanAttributes) -> None:
    add = getattr(ctx, "add_event", None)
    if add is not None:
        add(name, attributes)


class SubmitSpan:
    """Ends with the admission, even if a waiter leaves its owned settlement."""

    def __init__(self, adapter: DurableTelemetry, span: TelemetrySpan):
        self.adapter = adapter
        self.span = span
        self.admission: Admission | None = None
        self.owned = False

    def follow(self, settlement: asyncio.Future[Any]) -> None:
        self.owned = True
        if settlement.done():
            self._settled(settlement)
        else:
            settlement.add_done_callback(self._settled)

    def _settled(self, task: asyncio.Future[Any]) -> None:
        self.finish(not task.cancelled() and task.exception() is None)

    def finish(self, success: bool) -> None:
        if success and self.admission is not None:
            admission = self.admission
            self.adapter.guard(
                lambda: self.span.set_attributes(
                    {
                        "submission.id": admission.id,
                        "result": admission.status,
                    }
                ),
                None,
            )
        status = SpanStatus("ok" if success else "error")
        try:
            self.adapter.guard(lambda: self.span.set_status(status), None)
        finally:
            self.adapter.guard(lambda: self.span.end(), None)


class DurableTelemetry:
    def __init__(self, root: TelemetryContext | None, sink: OnReport | None):
        self.root = NOOP_TELEMETRY_CONTEXT if root is None else root
        self.sink = sink

    def report(
        self,
        value: Report,
        ctx: TelemetryContext | None = None,
        extension: str | None = None,
    ) -> None:
        """``extension`` is the report's resolved extension label (decision
        10); without one a named extension is ``unresolved``."""
        safe_report(self.sink, value)
        # A report's own telemetry failures never produce another report.
        with suppress(Exception, asyncio.CancelledError):
            metrics = self.root.metrics
            if metrics is not None:
                create_typed_metrics(metrics, [DURABLE_TELEMETRY_SCHEMA]).counter(
                    "pi.durable.reports"
                ).add(1, {"type": value.kind})
        if ctx is not None:
            with suppress(Exception, asyncio.CancelledError):
                _event(
                    ctx,
                    "pi.durable.report",
                    {
                        "type": value.kind,
                        "reason": value.reason,
                        "task.id": value.task.id if value.task else None,
                        "extension": None
                        if value.extension is None
                        else extension or "unresolved",
                    },
                )

    def measure(
        self,
        name: str,
        value: float,
        attributes: SpanAttributes,
        context: TelemetryContext | None = None,
    ) -> bool:
        """One measurement of durable's schema (``pi.durable.tasks.active``
        or ``pi.durable.phase.duration``): whether the adapter took it
        without raising.
        A throwing adapter is reported; no ``metrics`` capability sends
        nothing."""

        def record() -> bool:
            metrics = self.root.metrics
            if metrics is None:
                return False
            typed = create_typed_metrics(metrics, [DURABLE_TELEMETRY_SCHEMA])
            if name == "pi.durable.phase.duration":
                typed.histogram(name).record(value, attributes, context)
            else:
                typed.up_down_counter(name).add(value, attributes)
            return True

        return self.guard(record, False)

    def guard(self, call: Callable[[], T], fallback: T) -> T:
        try:
            return call()
        except (Exception, asyncio.CancelledError) as error:  # noqa: BLE001
            with suppress(asyncio.CancelledError):
                self.report(Report("host_error", error, callback="telemetry"))
            return fallback

    def inject(self, ctx: TelemetryContext | None) -> dict[str, str] | None:
        if ctx is None or ctx is NOOP_TELEMETRY_CONTEXT:
            return None

        def read() -> dict[str, str] | None:
            propagation = ctx.propagation
            value = propagation.inject(ctx) if propagation is not None else None
            if value is None:
                return None
            carrier(value)
            return cast("dict[str, str]", OwnedJson(value).thaw()) or None

        return self.guard(read, None)

    def link_run(self, span: TelemetrySpan, trace: dict[str, str]) -> None:
        """Link ``span`` to a stored run trace; the adapter gets a
        detached copy, never the stored record's own carrier."""
        detached = dict(trace)

        def link() -> None:
            propagation = span.propagation
            if propagation is not None:
                span.add_link(SpanLink(propagation.extract(detached)))

        self.guard(link, None)

    @contextmanager
    def submit_span(
        self, cid: int, kind: str, caller: TelemetryContext | None
    ) -> Iterator[SubmitSpan]:
        parent = caller if kind == "write" and caller is not None else self.root
        options = SpanOptions(
            "pi.durable.submit",
            {"conversation.id": safe_integer(cid), "submission.type": kind},
        )
        fallback: TelemetrySpan = NOOP_TELEMETRY_CONTEXT
        span = self.guard(lambda: parent.start_span(options), fallback)
        scope = SubmitSpan(self, span)
        try:
            if kind != "write" and caller is not None:
                self.guard(lambda: span.add_link(SpanLink(caller)), None)
            yield scope
        except BaseException:
            if not scope.owned:
                scope.finish(False)
            raise
        else:
            if not scope.owned:
                scope.finish(True)

    def published(
        self, ctx: TelemetryContext | None, tables: tuple[StorageWrite, ...]
    ) -> None:
        if ctx is None or ctx is NOOP_TELEMETRY_CONTEXT:
            return
        for write in tables:
            kind = write.head.type
            if kind not in ("entry", "submission"):
                continue
            row = cast("dict[str, Any]", write.to_tree()["value"])
            if kind == "entry":
                name = row["kind"]
                self.event(
                    ctx,
                    "pi.durable.entry",
                    {
                        "entry.id": row["id"],
                        "entry.kind": name if name in _ENTRY_KINDS else "custom",
                    },
                )
            elif row["status"] in ("done", "unanswered"):
                self.event(
                    ctx,
                    "pi.durable.submission",
                    {
                        "submission.id": row["id"],
                        "status": row["status"],
                        "answer.entry_id": row.get("answer"),
                    },
                )

    def event(
        self, ctx: TelemetryContext, name: str, attributes: SpanAttributes
    ) -> None:
        self.guard(lambda: _event(ctx, name, attributes), None)
