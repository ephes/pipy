import asyncio

import pytest

from pipy_harness.native.telemetry import (
    NOOP_TELEMETRY_CONTEXT,
    InMemoryTelemetryContext,
    SpanOptions,
)
from pipy_harness.native.telemetry.testing import (
    AdapterFixture,
    check_adapter_conformance,
)


def recording_fixture():
    context = InMemoryTelemetryContext()
    return AdapterFixture(context, context.get_spans, context.get_metrics)


@pytest.mark.parametrize(
    "factory", [lambda: AdapterFixture(NOOP_TELEMETRY_CONTEXT), recording_fixture]
)
def test_adapter_conformance(factory):
    asyncio.run(check_adapter_conformance(factory))


def test_conformance_rejects_an_adapter_that_drops_the_span_name():
    class BrokenRecorder(InMemoryTelemetryContext):
        def start_span(self, options):
            return super().start_span(SpanOptions("lost"))

    def broken():
        context = BrokenRecorder()
        return AdapterFixture(context, context.get_spans, context.get_metrics)

    with pytest.raises(AssertionError):
        asyncio.run(check_adapter_conformance(broken))


def test_conformance_rejects_an_adapter_that_loses_its_own_parents():
    class RootOnExtract(InMemoryTelemetryContext):
        def extract(self, carrier):
            parent = super().extract(carrier)
            own = carrier is not None and carrier.get("pi-memory-scope") == self._scope
            return self if own else parent

    def broken():
        context = RootOnExtract()
        return AdapterFixture(context, context.get_spans, context.get_metrics)

    with pytest.raises(AssertionError):
        asyncio.run(check_adapter_conformance(broken))
