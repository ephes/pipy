"""DE40a. Pi's captured JSONL lines and Memory's unpublished candidates."""

import json
import runpy
from pathlib import Path

import pytest

from pipy_harness.native.durable import memory
from pipy_harness.native.durable.codec import OwnedJson
from pipy_harness.native.durable.jsonl import _JsonlMemory
from pipy_harness.native.durable.jsonl_format import (
    JsonlCorruptionError,
    encode_commit,
    parse_main_marker,
    parse_sidecar_record,
)
from pipy_harness.native.durable.memory import MemoryStorage
from pipy_harness.native.durable.records import RecordError
from pipy_harness.native.durable.sqlite_schema import StorageCorruption
from pipy_harness.native.durable.storage import StorageClosedError, StorageWrite

ROOT = Path(__file__).resolve().parents[2]
CASES = runpy.run_path(str(ROOT / "scripts/durable_reference/jsonl_format_cases.py"))[
    "cases"
]()
PI = json.loads(
    (ROOT / "tests/fixtures/durable/jsonl-format-v1.expected.json").read_text()
)["lines"]


@pytest.mark.parametrize("name", CASES)
def test_pi_lines_and_lossless_reassembly(name):
    seq = list(CASES).index(name) + 1
    writes = CASES[name]
    marker, sidecars = encode_commit(seq, tuple(StorageWrite(w) for w in writes))
    expected = PI[name]
    assert marker == expected["marker"].encode()
    expected_files = {
        file: lines.encode() for file, lines in expected["sidecars"].items()
    }
    if name == "native-values":
        # Pi's spelling of this value is captured independently alongside the others.
        assert (
            b"1,0,100000000000000000000,1e+21,1000000000000000100"
            in expected_files["doc-5.jsonl"]
        )
        expected_files["doc-5.jsonl"] = (
            '{"format":1,"type":"record","seq":7,"ordinal":0,"payload":{"type":"document",'
            '"id":5,"content":{"kind":"base","version":0.5,"value":{"data":'
            "[1.0,-0.0,100000000000000000000.0,1.0e+21,1000000000000000128,"
            '"\\ud83c\\udf31","🌱",{"z":0,"2":{},"1":[]}]}}}}\n'
        ).encode()
    assert sidecars == expected_files
    records = {}
    for file, lines in sidecars.items():
        for number, line in enumerate(lines.split(b"\n")[:-1], 1):
            record = parse_sidecar_record(line, file, number)
            assert record["seq"] == seq
            records[record["ordinal"]] = record["payload"]
    decoded = []
    main = parse_main_marker(marker, 1)
    assert main["seq"] == seq
    for op in main["writes"]:
        if "ordinal" in op:
            payload = records.pop(op["ordinal"])
            if op["type"] == "task.sidecar":
                op = payload
            else:
                op = {k: v for k, v in op.items() if k != "ordinal"}
                op["content"] = payload["content"]
        decoded.append(op)
    assert not records
    assert OwnedJson(decoded) == OwnedJson(writes)


MAIN = {"format": 1, "type": "commit", "seq": 1, "writes": []}
SIDE = {"format": 1, "type": "record", "seq": 1, "ordinal": 0}
BASE = {"kind": "base", "version": 1, "value": {}}
TASK = {"id": 2, "state": {"status": "terminal"}}


@pytest.mark.parametrize(
    "row",
    [
        None,
        {**MAIN, "format": True},
        {**MAIN, "type": "record"},
        {**MAIN, "seq": 0},
        {**MAIN, "seq": 2**53},
        {**MAIN, "writes": {}},
    ],
)
def test_bad_marker(row):
    with pytest.raises(JsonlCorruptionError, match="main.jsonl line 3"):
        parse_main_marker(json.dumps(row).encode(), 3)


@pytest.mark.parametrize(
    "op",
    [
        [],
        {},
        {"type": 1},
        {"type": "private-value"},
        *(
            {"type": kind, "value": val}
            for kind in ("entry", "submission", "conversation")
            for val in (["bad record"], {"id": True})
        ),
        *(
            {"type": "task", "value": val}
            for val in (
                None,
                {**TASK, "id": 2.5},
                {**TASK, "state": []},
                {**TASK, "state": {"status": "pending"}},
            )
        ),
        {"type": "document.retire", "id": 1.5},
        *(
            {"type": kind, **{"id": 1, "ordinal": 0, field: bad}}
            for kind in ("task.sidecar", "document.change")
            for field, bad in (("id", "1"), ("ordinal", -1), ("ordinal", True))
        ),
        *(
            {"type": "document.create", "record": record, "ordinal": ordinal}
            for record, ordinal in (
                ([], 0),
                ({"id": None}, 0),
                ({"id": 2}, -1),
                ({"id": 2}, 0.5),
            )
        ),
    ],
)
def test_bad_operation(op):
    with pytest.raises(StorageCorruption, match="main.jsonl line 8") as exc:
        parse_main_marker(json.dumps({**MAIN, "writes": [op]}).encode(), 8)
    assert type(exc.value) is JsonlCorruptionError
    assert "private-value" not in str(exc.value)


@pytest.mark.parametrize(
    "row",
    [
        None,
        SIDE,
        {**SIDE, "payload": []},
        {**SIDE, "payload": {"type": 1}},
        *(
            {
                **SIDE,
                "payload": {"type": "task", "value": {"id": 1, "state": {}}},
                key: bad,
            }
            for key, bad in (
                ("seq", 0),
                ("seq", 0.5),
                ("format", True),
                ("type", "commit"),
                ("ordinal", False),
                ("ordinal", -1),
            )
        ),
        {**SIDE, "payload": {"type": "private-value"}},
        *(
            {**SIDE, "payload": {"type": "task", "value": val}}
            for val in (None, {**TASK, "id": None}, {**TASK, "state": []}, TASK)
        ),
        {**SIDE, "payload": {"type": "document", "id": True, "content": BASE}},
        *(
            {**SIDE, "payload": {"type": "document", "id": 1, "content": content}}
            for content in (
                ["bad content"],
                {**BASE, "version": False},
                {**BASE, "kind": "private-value"},
                {**BASE, "value": []},
                {"kind": "delta", "version": 1, "ops": {}},
            )
        ),
    ],
)
def test_bad_sidecar(row):
    with pytest.raises(JsonlCorruptionError, match="doc-1.jsonl line 4") as exc:
        parse_sidecar_record(json.dumps(row).encode(), "doc-1.jsonl", 4)
    assert "private-value" not in str(exc.value)


@pytest.mark.parametrize(
    "raw", [b'"\xff"', b'"\\ud80z"', b"NaN", b'{"a":1e999}', b'{"a":}', b"{}{}"]
)
def test_bad_complete_line(raw):
    for parse, args in (
        (parse_main_marker, (9,)),
        (parse_sidecar_record, ("task-2.jsonl", 9)),
    ):
        with pytest.raises(JsonlCorruptionError, match="line 9"):
            parse(raw, *args)


def test_pi_shortest_large_integer_and_native_versions():
    line = b'{"format":1,"type":"record","seq":1,"ordinal":0,"payload":{"type":"document","id":2,"content":{"kind":"base","version":0,"value":{"n":1000000000000000100}}}}'
    content = parse_sidecar_record(line, "doc-2.jsonl", 1)["payload"]["content"]
    assert content == {
        "kind": "base",
        "version": 0,
        "value": {"n": 1000000000000000128},
    }


def test_deep_owned_data_roundtrips():
    nested = {}
    for _ in range(1500):
        nested = {"next": nested}
    value = {
        "type": "entry",
        "value": {"id": 2, "conversationId": 1, "kind": "deep", "data": nested},
    }
    marker, _ = encode_commit(1, (StorageWrite(value),))
    assert OwnedJson(parse_main_marker(marker, 1)["writes"]) == OwnedJson([value])


def test_prepare_resolves_copy_at_gap_and_adopts_chain_once():
    store = _JsonlMemory()
    create = CASES["mixed"][4]
    prepared = store.prepare((StorageWrite(create),), seq=9)
    copy = {
        "type": "document.copy",
        "record": CASES["resolved-copy"][0]["record"],
        "source": {"id": 5, "at": "current"},
    }
    copied = store.prepare((StorageWrite(copy),), after=prepared)
    assert copied.seq == 10
    assert copied.writes[0].to_tree() == {
        "type": "document.create",
        "record": copy["record"],
        "content": create["content"],
    }
    assert store.document(5) is None and store.document(6) is None
    store.adopt(copied)
    assert store.document(5).to_tree()["record"]["createdAt"] == 9
    assert store.document(6).to_tree()["record"]["createdAt"] == 10
    with pytest.raises(RuntimeError, match="stale"):
        store.adopt(prepared)
    with pytest.raises(RuntimeError):
        store.prepare((), seq=10)
    assert store.prepare(()).seq == 11


def test_refusal_matches_memory_commit_and_preserves_state():
    batch = (StorageWrite(CASES["mixed"][0]),) * 2
    refused = MemoryStorage().commit((batch,), lambda *_: None).refused
    assert refused is not None
    store = _JsonlMemory()
    with pytest.raises(type(refused)) as exc:
        store.prepare(batch)
    assert str(exc.value) == str(refused)
    assert store.conversation(1) is None
    assert store.prepare(()).seq == 1


def test_candidate_invalidated_by_mint_or_close():
    store = _JsonlMemory()
    candidate = store.prepare(())
    assert store.mint_id() == 2
    with pytest.raises(RuntimeError, match="stale"):
        store.adopt(candidate)
    candidate = store.prepare(())
    store.close()
    with pytest.raises(StorageClosedError):
        store.adopt(candidate)


def test_pi_capture_records_its_runtime():
    fixture = json.loads(
        (ROOT / "tests/fixtures/durable/jsonl-format-v1.expected.json").read_text()
    )
    assert fixture["pin"] == "f9a26365568127461c47a07a37dcb42c140a3ac5"
    assert fixture["node"].startswith("v")


def test_framing_numbers_written_as_floats_replay_as_integers():
    # Pi's Number.isSafeInteger admits 1.0; the framing must still replay.
    marker = parse_main_marker(
        b'{"format":1.0,"type":"commit","seq":2.0,"writes":['
        b'{"type":"document.retire","id":5.0},'
        b'{"type":"task.sidecar","id":4.0,"ordinal":0.0},'
        b'{"type":"document.change","id":5.0,"ordinal":1.0},'
        b'{"type":"document.create","record":{"id":6.0},"ordinal":2.0},'
        b'{"type":"entry","value":{"id":7.0,"conversationId":1,"kind":"k","data":1.0}}]}',
        1,
    )
    assert type(marker["seq"]) is int and marker["seq"] == 2
    framing = [(op.get("id"), op.get("ordinal")) for op in marker["writes"][:3]]
    assert framing == [(5, None), (4, 0), (5, 1)]
    assert all(type(n) is int for pair in framing for n in pair if n is not None)
    assert type(marker["writes"][3]["ordinal"]) is int
    # Stored values keep their numeric types.
    assert type(marker["writes"][3]["record"]["id"]) is float
    assert type(marker["writes"][4]["value"]["data"]) is float
    record = parse_sidecar_record(
        b'{"format":1,"type":"record","seq":3.0,"ordinal":1.0,"payload":'
        b'{"type":"document","id":5.0,"content":{"kind":"base","version":1.0,"value":{}}}}',
        "doc-5.jsonl",
        1,
    )
    assert (record["seq"], record["ordinal"], record["payload"]["id"]) == (3, 1, 5)
    assert type(record["seq"]) is type(record["ordinal"]) is int
    assert type(record["payload"]["id"]) is int
    assert type(record["payload"]["content"]["version"]) is float
    assert _JsonlMemory().prepare((), seq=marker["seq"]).seq == 2
    # Stored values are not normalized: the storage port refuses a record ID
    # written as 1.0, which neither implementation writes (DE40b: corruption).
    with pytest.raises(RecordError, match="exact safe integer"):
        StorageWrite(marker["writes"][4])


@pytest.mark.parametrize("extra", [None, 2.5, "x"])
def test_retire_ignores_an_unvalidated_ordinal(extra):
    marker = parse_main_marker(
        json.dumps(
            {
                **MAIN,
                "writes": [{"type": "document.retire", "id": 5.0, "ordinal": extra}],
            }
        ).encode(),
        1,
    )
    (op,) = marker["writes"]
    assert op == {"type": "document.retire", "id": 5, "ordinal": extra}
    assert type(op["id"]) is int


def test_only_the_last_preparation_of_a_chain_is_adopted_or_extended():
    # A call's preparations share one candidate (DE-memidx): an earlier one
    # stands for a prefix the candidate has already moved past.
    store = _JsonlMemory()
    first = store.prepare((StorageWrite(CASES["mixed"][0]),))
    second = store.prepare((), after=first)
    with pytest.raises(RuntimeError, match="later one extended"):
        store.adopt(first)
    with pytest.raises(RuntimeError, match="later one extended"):
        store.prepare((), after=first)
    assert store.conversation(1) is None
    store.adopt(second)
    assert store.conversation(1) is not None and store.prepare(()).seq == 3


@pytest.mark.parametrize("advance", ["replay", "commit"])
def test_a_batch_applied_in_place_makes_a_preparation_stale(advance):
    # Memory's own paths change the state in place and keep its identity.
    store = _JsonlMemory()
    candidate = store.prepare((StorageWrite(CASES["mixed"][0]),))
    if advance == "replay":
        store.replay((), 4)
    else:
        store.commit(((),), lambda *_: None)
    with pytest.raises(RuntimeError, match="stale"):
        store.adopt(candidate)
    with pytest.raises(RuntimeError, match="stale"):
        store.prepare((), after=candidate)
    assert store.conversation(1) is None


def test_the_seq_is_checked_before_the_state_is_copied(monkeypatch):
    store = _JsonlMemory()
    store.adopt(store.prepare((), seq=3))

    def no_room(self):
        raise MemoryError("no room for the candidate")

    monkeypatch.setattr(memory._State, "detached", no_room)
    with pytest.raises(RuntimeError, match="does not strictly increase"):
        store.prepare((), seq=2)
    with pytest.raises(RuntimeError, match="integer commit sequence"):
        store.prepare((), seq=True)
    with pytest.raises(MemoryError):
        store.prepare((), seq=4)
