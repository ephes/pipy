"""A telemetry adapter that raises on demand, and a stored-state dump (DE39e).

``Faulty`` wraps an ``InMemoryTelemetryContext``: every adapter method durable
calls asks ``plan(method)`` first and raises ``AdapterDown`` when it says so,
counting the raise. With ``chaos(seed)`` the plan raises at seeded points of
every method (decision 11's chaos adapter). The wrapper keeps the in-memory
recording of everything that did not raise, and logs the carriers its
``inject`` returned, the carriers it refused and the carriers ``extract``
refused, so a test can match stored carriers against them.
"""

from __future__ import annotations

import random
import re
import threading
from collections import Counter
from typing import Any

from pipy_harness.native.durable.storage import (
    ConversationQuery,
    DocumentQuery,
    EntryQuery,
    SubmissionQuery,
    TaskQuery,
)
from pipy_harness.native.telemetry import SpanLink

# Every adapter method durable calls (decision 11's seeded points).
METHODS = (
    "start_span",
    "set_attributes",
    "add_event",
    "add_link",
    "set_status",
    "end",
    "inject",
    "extract",
    "counter",
    "up_down_counter",
    "histogram",
)
# The fields successful propagation stores and NOOP does not (decision 11).
TELEMETRY_FIELDS = ("trace", "links")
NONCE = re.compile(r"[0-9a-f]{32}")
HEX = re.compile(r"[0-9a-f]+")
# A receipt's wall-clock stamp, outside the Session's clock.
STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?\+00:00")


class AdapterDown(RuntimeError):
    pass


class Faults:
    def __init__(self, plan):
        self._plan = plan
        self._lock = threading.Lock()
        self.throws: Counter[str] = Counter()
        self.injected: list[dict[str, str]] = []
        self.refused: list[dict[str, str]] = []
        self.unextracted: list[dict[str, str]] = []
        self.started: list[_Span] = []
        # ``inject`` returns this callable's value instead, when set.
        self.inject_as = None

    def check(self, method):
        with self._lock:
            fail = self._plan(method)
            if fail:
                self.throws[method] += 1
        if fail:
            raise AdapterDown(method)

    def record(self, bucket, value):
        with self._lock:
            bucket.append(value)


def only(*methods):
    return lambda method: method in methods


def chaos(seed, rate=0.3):
    rng = random.Random(seed)
    return lambda _method: rng.random() < rate


def _inner(context):
    return context._inner if isinstance(context, _Context) else context


class _Instrument:
    def __init__(self, faults, method, inner):
        self._faults, self._method, self._inner = faults, method, inner

    def add(self, value, attributes=None):
        self._faults.check(self._method)
        self._inner.add(value, attributes)

    def record(self, value, attributes=None, context=None):
        self._faults.check(self._method)
        self._inner.record(value, attributes, _inner(context))


class _Metrics:
    def __init__(self, faults, inner):
        self._faults, self._inner = faults, inner

    def counter(self, name, options=None):
        return _Instrument(self._faults, "counter", self._inner.counter(name, options))

    def up_down_counter(self, name, options=None):
        made = self._inner.up_down_counter(name, options)
        return _Instrument(self._faults, "up_down_counter", made)

    def histogram(self, name, options=None):
        made = self._inner.histogram(name, options)
        return _Instrument(self._faults, "histogram", made)


class _Propagation:
    def __init__(self, faults, inner):
        self._faults, self._inner = faults, inner

    def inject(self, context):
        if self._faults.inject_as is not None:
            return self._faults.inject_as()
        value = self._inner.inject(_inner(context))
        try:
            self._faults.check("inject")
        except AdapterDown:
            if value is not None:
                self._faults.record(self._faults.refused, dict(value))
            raise
        if value is not None:
            self._faults.record(self._faults.injected, dict(value))
        return value

    def extract(self, carrier):
        try:
            self._faults.check("extract")
        except AdapterDown:
            self._faults.record(self._faults.unextracted, dict(carrier or {}))
            raise
        return _Context(self._faults, self._inner.extract(carrier))


class _Context:
    def __init__(self, faults, inner):
        self._faults, self._inner = faults, inner

    @property
    def metrics(self):
        inner = self._inner.metrics
        return None if inner is None else _Metrics(self._faults, inner)

    @property
    def propagation(self):
        inner = self._inner.propagation
        return None if inner is None else _Propagation(self._faults, inner)

    def start_span(self, options):
        self._faults.check("start_span")
        links = tuple(
            SpanLink(_inner(link.context), link.attributes) for link in options.links
        )
        made = self._inner.start_span(
            type(options)(options.name, options.attributes, links)
        )
        span = _Span(self._faults, made)
        self._faults.record(self._faults.started, span)
        return span


class _Span(_Context):
    def __init__(self, faults, inner):
        super().__init__(faults, inner)
        self.ends = 0

    def set_attributes(self, attributes):
        self._faults.check("set_attributes")
        self._inner.set_attributes(attributes)

    def add_event(self, name, attributes=None):
        self._faults.check("add_event")
        self._inner.add_event(name, attributes)

    def add_link(self, link):
        self._faults.check("add_link")
        self._inner.add_link(SpanLink(_inner(link.context), link.attributes))

    def set_status(self, status):
        self._faults.check("set_status")
        self._inner.set_status(status)

    def end(self, *args):
        with self._faults._lock:
            self.ends += 1
        self._faults.check("end")
        self._inner.end(*args)


class Faulty(_Context):
    """The root context of a faulty adapter over ``recorder``."""

    def __init__(self, recorder, plan):
        super().__init__(Faults(plan), recorder)
        self.recorder = recorder

    @property
    def faults(self) -> Faults:
        return self._faults

    def caller(self, options):
        """A caller's span the test starts itself; durable's calls on it
        follow the plan."""
        return _Span(self._faults, self._inner.start_span(options))


def _pages(fetch) -> list[Any]:
    found: list[Any] = []
    cursor = None
    while True:
        page = fetch(cursor)
        found.extend(row.to_tree() for row in page.items)
        cursor = page.next
        if cursor is None:
            return found


def _documents(storage, scope):
    rows = _pages(
        lambda c: storage.scan_documents(
            DocumentQuery({"scope": scope, "at": "current"}), 128, c
        )
    )
    values = []
    for row in rows:
        stored = storage.document(row["id"])
        values.append((row, None if stored is None else stored.to_tree()))
    return values


def dump(storage) -> dict[str, Any]:
    """Every record and current document of ``storage``."""
    conversations = _pages(
        lambda c: storage.scan_conversations(ConversationQuery({}), 128, c)
    )
    tasks = _pages(lambda c: storage.scan_tasks(TaskQuery({}), 128, c))
    scopes = [{"kind": "session"}]
    scopes += [
        {"kind": "conversation", "conversationId": r["id"]} for r in conversations
    ]
    scopes += [{"kind": "task", "taskId": r["id"]} for r in tasks]
    return {
        "conversations": conversations,
        "entries": {
            r["id"]: _pages(
                lambda c, cid=r["id"]: storage.scan_entries(
                    EntryQuery({"conversationId": cid}), 128, c
                )
            )
            for r in conversations
        },
        "tasks": tasks,
        "submissions": _pages(
            lambda c: storage.scan_submissions(SubmissionQuery({}), 128, c)
        ),
        "documents": [_documents(storage, scope) for scope in scopes],
    }


def _nonce(value):
    """A 32-hex nonce, or one spelled as the hex of its ASCII (a request's
    encoded node)."""
    if type(value) is not str:
        return False
    if NONCE.fullmatch(value):
        return True
    if len(value) == 64 and HEX.fullmatch(value):
        return NONCE.fullmatch(bytes.fromhex(value).decode("latin-1")) is not None
    return False


def strip(state):
    """``state`` without the telemetry fields of decision 11. Random nonces
    (a run's settlement keys) and receipts' wall-clock stamps differ between
    any two runs: they compare as placeholders, and a map keyed by nonces as
    its sorted values."""
    if isinstance(state, dict):
        kept = {k: strip(v) for k, v in state.items() if k not in TELEMETRY_FIELDS}
        if kept and all(_nonce(k) for k in kept):
            return sorted(kept.values(), key=repr)
        return kept
    if isinstance(state, (list, tuple)):
        return [strip(v) for v in state]
    if _nonce(state):
        return "<nonce>"
    if type(state) is str and STAMP.fullmatch(state):
        return "<stamp>"
    return state


def carriers(state):
    """Every stored ``trace`` carrier and link carrier: (field, carrier)."""
    found = []
    for row in [*state["tasks"], *state["submissions"]]:
        if "trace" in row:
            found.append(("trace", row["trace"]))
        for link in row.get("links", ()):
            found.append(("link", link))
    return found
