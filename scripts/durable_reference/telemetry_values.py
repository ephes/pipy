"""Phase ``telemetry-v1`` (DE39f): one normalization for Pi's and native's
telemetry recordings and reports, and the difference between two of them.

A raw capture is what ``telemetry_setup.ts`` writes per Pi test (and what
``tests/durable/telemetry_comparison_native.py`` builds from native
recorders): the recorders a case created, each with its spans (``id``,
``context``, ``parentContext``, ``links``, ``name``, merged ``attributes``,
``events``, ``status``, ``settled``) and measurements (``kind``, ``name``,
``value``, ``attributes``), and the reports its sink received (Pi's fields,
``error`` as the exception's class name).

Normalized (decision 12): ``pi.ai.*`` spans and measurements are removed and
counted (decision 9); record IDs become ``<namespace>#<n>`` in first-seen
order per namespace (the attributes of every span in recorder and start
order, by name; then every span's events; then the measurements; then the
reports); a span's parent and links name the related span by its
descriptor (name and start attributes, a submission's ID too; ``#<n>`` in
start order when several spans share it, which each such span's fact
carries as ``occurrence``), ``foreign`` for a carrier no
recorder of the case issued; durations and carriers are dropped. A case is
then three multisets: span facts, measurement sums (counters and up-down
counters: count and sum per name and attributes; histograms: count) and
report facts (kind, fields and error class). Comparing two cases gives the
facts only one side has, which a declaration pins by value.
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

# The record-ID attributes (decision 10) and the namespace each remaps into.
ID_NAMESPACES = {
    "task.id": "task",
    "submission.id": "submission",
    "entry.id": "entry",
    "answer.entry_id": "entry",
    "conversation.id": "conversation",
    "tool.call_id": "call",
}
# A span's identity among its case's spans: the schema's start attributes,
# plus the submission a submit span admitted.
DESCRIPTOR_KEYS = {
    "pi.durable.submit": (
        "submission.type",
        "conversation.id",
        "submission.id",
    ),
    "pi.durable.phase": ("task.id", "task.name", "phase", "kind", "resumed"),
}
REMOVED_PREFIX = "pi.ai."
TEST_FILES = (
    "harness-telemetry",
    "harness-telemetry-options",
    "harness-reports",
)


def case_name(file: str, name: str) -> str:
    """``<test file stem>: <test title>``."""
    stem = file.rsplit("/", 1)[-1].removesuffix(".test.ts")
    return f"{stem}: {name}"


def _number(value: Any) -> Any:
    """JSON numbers as one type: an integral float is an int (Pi's numbers
    have no int/float distinction)."""
    if type(value) is float and value.is_integer():
        return int(value)
    return value


class _Ids:
    def __init__(self) -> None:
        self.seen: dict[tuple[str, str], str] = {}
        self.counts: Counter[str] = Counter()

    def map(self, namespace: str, value: Any) -> str:
        key = (namespace, json.dumps(value))
        if key not in self.seen:
            self.counts[namespace] += 1
            self.seen[key] = f"{namespace}#{self.counts[namespace]}"
        return self.seen[key]

    def attributes(self, attributes: dict[str, Any]) -> dict[str, Any]:
        out = {}
        for name in sorted(attributes):
            value = attributes[name]
            namespace = ID_NAMESPACES.get(name)
            out[name] = (
                self.map(namespace, value) if namespace is not None else _number(value)
            )
        return out


def _key(carrier: Any) -> tuple[Any, Any] | None:
    if type(carrier) is not dict:
        return None
    return (carrier.get("pi-memory-scope"), carrier.get("pi-memory-span"))


def _descriptor(name: str, attributes: dict[str, Any]) -> str:
    keys = DESCRIPTOR_KEYS.get(name, ())
    shown = {k: attributes[k] for k in keys if k in attributes}
    return name if not shown else f"{name} {json.dumps(shown, sort_keys=True)}"


def _status(status: dict[str, Any]) -> dict[str, Any]:
    if status.get("status") != "error":
        return {"status": status.get("status")}
    error = status.get("error")
    if not error:
        return {"status": "error"}
    return {"status": "error", "name": error["name"], "message": error["message"]}


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _span_facts(spans: list[dict[str, Any]], ids: _Ids) -> list[str]:
    # Remap in recorder and start order: attributes first, then events.
    attributes = [ids.attributes(span["attributes"]) for span in spans]
    events = [
        [[e["name"], ids.attributes(e["attributes"])] for e in span["events"]]
        for span in spans
    ]
    # Spans with equal descriptors are told apart by their start order.
    named = [
        _descriptor(span["name"], shown)
        for span, shown in zip(spans, attributes, strict=True)
    ]
    totals = Counter(named)
    seen: Counter[str] = Counter()
    descriptors = {}
    occurrences: list[int | None] = []
    for span, name in zip(spans, named, strict=True):
        seen[name] += 1
        occurrence = None if totals[name] == 1 else seen[name]
        occurrences.append(occurrence)
        shown_name = name if occurrence is None else f"{name} #{occurrence}"
        descriptors[_key(span["context"])] = shown_name

    def related(carrier: Any) -> str | None:
        if carrier is None:
            return None
        return descriptors.get(_key(carrier), "foreign")

    facts = []
    for span, shown, recorded, occurrence in zip(
        spans, attributes, events, occurrences, strict=True
    ):
        fact: dict[str, Any] = {
            "name": span["name"],
            "attributes": shown,
            "parent": related(span["parentContext"]),
            "links": [
                [related(link["context"]), ids.attributes(link["attributes"])]
                for link in span["links"]
            ],
            "events": recorded,
            "status": _status(span["status"]),
        }
        if occurrence is not None:
            # The span's own number, as its relatives name it.
            fact["occurrence"] = occurrence
        if not span["settled"]:
            fact["settled"] = False
        facts.append(_canonical(fact))
    return sorted(facts)


def _sums(metrics: list[dict[str, Any]], ids: _Ids) -> dict[str, dict[str, Any]]:
    sums: dict[str, dict[str, Any]] = {}
    for metric in metrics:
        key = _canonical(
            [metric["kind"], metric["name"], ids.attributes(metric["attributes"])]
        )
        entry = sums.setdefault(key, {"count": 0})
        entry["count"] += 1
        if metric["kind"] != "histogram":
            entry["sum"] = _number(entry.get("sum", 0) + metric["value"])
    return {key: sums[key] for key in sorted(sums)}


def _report_fact(report: dict[str, Any], ids: _Ids) -> str:
    fact = {}
    for name in sorted(report):
        value = report[name]
        if name == "task":
            value = {
                "id": ids.map("task", value["id"]),
                "kind": value["kind"],
                "conversationId": ids.map("conversation", value["conversationId"]),
            }
        elif name == "conversationId":
            value = ids.map("conversation", value)
        else:
            value = _number(value)
        fact[name] = value
    return _canonical(fact)


def normalize(raw: dict[str, Any]) -> dict[str, Any]:
    """The normalized case of one raw capture."""

    ids = _Ids()
    removed: Counter[str] = Counter()
    spans, metrics = [], []
    for recorder in raw["recorders"]:
        for span in recorder["spans"]:
            if span["name"].startswith(REMOVED_PREFIX):
                removed["span " + span["name"]] += 1
            else:
                spans.append(span)
    for recorder in raw["recorders"]:
        for metric in recorder["metrics"]:
            if metric["name"].startswith(REMOVED_PREFIX):
                removed["metric " + metric["name"]] += 1
            else:
                metrics.append(metric)
    facts = _span_facts(spans, ids)
    sums = _sums(metrics, ids)
    reports = [_report_fact(report, ids) for report in raw["reports"]]
    # How often a failing onWake is offered again depends on how many
    # publications kick the wake observer before its next sample (both
    # runtimes coalesce kicks): it counts once.
    onwake = [r for r in reports if json.loads(r).get("callback") == "onWake"]
    reports = [r for r in reports if r not in onwake] + sorted(set(onwake))
    return {
        "spans": facts,
        "metrics": sums,
        "reports": sorted(reports),
        "removed": dict(sorted(removed.items())),
    }


def _only(left: list[str], right: list[str]) -> list[str]:
    return sorted((Counter(left) - Counter(right)).elements())


def difference(pi: dict[str, Any], native: dict[str, Any]) -> dict[str, Any]:
    """What only one side of a case has: span and report facts per side,
    and every measurement key whose sums differ, with both values. Empty
    when the cases are equal (``removed`` is Pi's alone: native records no
    ``pi.ai.*``, decision 9)."""

    found: dict[str, Any] = {}
    for part in ("spans", "reports"):
        pi_only, native_only = (
            _only(pi[part], native[part]),
            _only(native[part], pi[part]),
        )
        if pi_only or native_only:
            found[part] = {"pi": pi_only, "native": native_only}
    metrics = {
        key: {"pi": pi["metrics"].get(key), "native": native["metrics"].get(key)}
        for key in sorted(set(pi["metrics"]) | set(native["metrics"]))
        if pi["metrics"].get(key) != native["metrics"].get(key)
    }
    if metrics:
        found["metrics"] = metrics
    return found
