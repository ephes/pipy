"""Inputs for the pinned Pi JSONL encoder. Print as JSON for the Node driver."""

import json
import sys


def cases():
    shared = {
        "ascii": '"\\/',
        "unicode": "Grüße 水 🌱\u2028\u2029",
        "controls": "".join(map(chr, range(32))),
        "surrogates": "\ud800,\udfff,\\ud800",
        "numbers": [
            0,
            -(2**53 - 1),
            2**53 - 1,
            5e-324,
            1e-7,
            1e-6,
            1.2345678901234567,
            -0.000012,
            4503599627370495.5,
        ],
        "empty": [{}, [[]], True, False, None],
    }
    task = {
        "id": 4,
        "conversationId": 1,
        "kind": "work",
        "version": 1,
        "input": None,
        "background": False,
        "abortRequested": False,
    }
    live = {
        "type": "task",
        "value": {**task, "state": {"status": "pending", "checkpoint": None}},
    }
    terminal = {
        "type": "task",
        "value": {
            **task,
            "state": {
                "status": "terminal",
                "outcome": {"status": "completed", "result": None},
            },
        },
    }
    record = {
        "id": 5,
        "kind": "counter",
        "scope": {"kind": "conversation", "conversationId": 1},
        "history": "rewindable",
        "fork": "asOf",
    }
    base = {"kind": "base", "version": 1, "value": shared}
    create = {"type": "document.create", "record": record, "content": base}
    return {
        "mixed": [
            {"type": "conversation", "value": {"id": 1}},
            {
                "type": "entry",
                "value": {"id": 2, "conversationId": 1, "kind": "data", "data": shared},
            },
            {
                "type": "submission",
                "value": {
                    "id": 3,
                    "conversationId": 1,
                    "type": "input",
                    "status": "queued",
                },
            },
            live,
            create,
            live,
            terminal,
        ],
        "change-base": [{"type": "document.change", "id": 5, "content": base}],
        "change-delta": [
            {
                "type": "document.change",
                "id": 5,
                "content": {
                    "kind": "delta",
                    "version": 1,
                    "ops": [["s", ["count"], 1]],
                },
            }
        ],
        "resolved-copy": [
            {
                **create,
                "record": {
                    **record,
                    "id": 6,
                    "scope": {"kind": "conversation", "conversationId": 7},
                },
                "content": {**base, "value": {**shared, "count": 1}},
            }
        ],
        "retire": [{"type": "document.retire", "id": 5}],
        "empty": [],
        "native-values": [
            {
                "type": "document.change",
                "id": 5,
                "content": {
                    "kind": "base",
                    "version": 0.5,
                    "value": {
                        "data": [
                            1.0,
                            -0.0,
                            1e20,
                            1e21,
                            1000000000000000128,
                            "\ud83c\udf31",
                            "🌱",
                            {"z": 0, "2": {}, "1": []},
                        ],
                    },
                },
            }
        ],
    }


if __name__ == "__main__":
    json.dump(cases(), sys.stdout)
