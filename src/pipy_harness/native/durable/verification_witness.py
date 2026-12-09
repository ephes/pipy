"""Private readers for original admission and effect records (DE13f).

Read the detached export outside the Session. Only bind_witness needs the
Session line; it has no writer, scheduler, file or effect-authority handle.
"""

from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from pipy_harness.native.agent.messages import AgentToolCall

from .adjudication import fingerprint
from .codec import OwnedJson
from .historical_evidence import MEMO, REPAIR, WITNESS, _memo, classify
from .product_binding import generation_run, run_membership, run_seed
from .records import EntryId, SubmissionId, safe_integer, shape
from .recovery_catalog import RecoveryCatalog
from .resolution_values import ResolutionError
from .storage import Storage, SubmissionQuery

Tree = dict[str, Any]
_MAX_BYTES = 64 * 1024
_IDS = {"conversation", "root", "initial_entry", "parent", "task", "assistant"}
_STRINGS = {"store", "workspace", "call_id", "tool"}


@dataclass(frozen=True, slots=True, repr=False)
class Witness:
    source: str
    record_id: str
    digest: str
    decision: str
    attempt: OwnedJson

    def identity(self) -> Tree:
        return {"source": self.source, "id": self.record_id, "digest": self.digest}


def _unique(pairs: list[tuple[str, object]]) -> Tree:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ResolutionError("incompatible")
    return result


def _digest(value: object) -> str:
    if type(value) is not str or re.fullmatch("[0-9a-f]{64}", value) is None:
        raise ResolutionError("incompatible")
    return value


def _attempt(value: object) -> OwnedJson:
    attempt = shape(value, _IDS | _STRINGS | {"request_id", "key", "initial_digest"})
    for field in _IDS:
        safe_integer(attempt[field])
    if any(type(attempt[f]) is not str or not attempt[f] for f in _STRINGS):
        raise ResolutionError("incompatible")
    if attempt["request_id"] is not None and type(attempt["request_id"]) is not str:
        raise ResolutionError("incompatible")
    key = attempt["key"]
    if key is not None and (type(key) is not str or not key):
        raise ResolutionError("incompatible")
    _digest(attempt["initial_digest"])
    return OwnedJson(attempt)


def _disposition(record: Tree) -> str:
    fields = {"source", "id", "state", "attempt"}
    if (record.get("source"), record.get("state")) == ("effect", "closed_unapplied"):
        shape(record, fields | {"all_effects", "writers_closed"})
        if (
            record["all_effects"] is True
            and record["writers_closed"] is True
            and record["attempt"]["key"] is not None
        ):
            return "not_applied"
    else:
        shape(record, fields)
        if (record["source"], record["state"]) == (
            "journal",
            "rejected_before_dispatch",
        ):
            return "not_applied"
        if (record["source"], record["state"]) == ("effect", "committed"):
            return "applied"
    raise ResolutionError("not_supported")


def read_witness(path: Path) -> Witness:
    """One bounded UTF-8 JSON object from a regular file. Never open a writer."""
    try:
        # Nonblocking open also lets us refuse a FIFO without waiting for a peer.
        with open(path, "rb", opener=_open_readonly) as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ResolutionError("incompatible")
            data = stream.read(_MAX_BYTES + 1)
        if len(data) > _MAX_BYTES:
            raise ResolutionError("incompatible")
        envelope = shape(
            json.loads(data.decode("utf-8"), object_pairs_hook=_unique),
            {"version", "record", "digest"},
        )
        if type(envelope["version"]) is not int or envelope["version"] != 1:
            raise ResolutionError("incompatible")
        record = envelope["record"]
        if (
            type(record) is not dict
            or type(record.get("id")) is not str
            or not record["id"]
        ):
            raise ResolutionError("incompatible")
        attempt = _attempt(record["attempt"])
        decision = _disposition(record)
        digest = _digest(envelope["digest"])
        if fingerprint(record) != digest:
            raise ResolutionError("incompatible")
        return Witness(record["source"], record["id"], digest, decision, attempt)
    except ResolutionError:
        raise
    except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
        raise ResolutionError("incompatible") from None


def _open_readonly(path: str, flags: int) -> int:
    return os.open(path, flags | getattr(os, "O_NONBLOCK", 0))


def _submission(
    storage: Storage, header: Tree, parent: int, *, require_active: bool
) -> tuple[int, int, str | None]:
    cid = header["conversation"]
    root = generation_run(storage, header, parent)
    if root is None:
        # Pre-submission records still have a validated initial root and seed.
        if (
            "latest_generation" in header
            or storage.scan_submissions(
                SubmissionQuery({"conversationId": cid}), 1
            ).items
        ):
            raise ResolutionError("incompatible")
        return (
            safe_integer(header["initial_generation"]),
            safe_integer(header["initial_entry"]),
            header.get("initial_request_id"),
        )
    run = run_membership(storage, cid, root)
    if (
        safe_integer(run["runId"]) != root
        or require_active
        and (not run["active"] or safe_integer(run["taskId"]) != parent)
    ):
        raise ResolutionError("incompatible")
    first = storage.submission(SubmissionId(safe_integer(run["inputs"][0])))
    row = {} if first is None else first.to_tree()
    if (row.get("type"), row.get("conversationId"), row.get("runId")) != (
        "input",
        cid,
        root,
    ):
        raise ResolutionError("incompatible")
    entry = safe_integer(row.get("entry"))
    if root == header["initial_generation"] and entry != header["initial_entry"]:
        raise ResolutionError("incompatible")
    run_seed(storage, header, root)
    return root, entry, cast(str | None, row.get("requestId"))


def bind_witness(
    storage: Storage, facts: Tree, catalog: RecoveryCatalog, witness: Witness
) -> str:
    """Reclassify the captured target and compare the entire original source join."""
    evidence = classify(storage, facts, catalog)
    if evidence.action == REPAIR:
        raise ResolutionError("receipt_held_needs_repair")
    if evidence.action != WITNESS or evidence.call is None:
        raise ResolutionError("not_supported")
    task, header = facts["task"], facts["header"]
    key = task.get("memos", {}).get(MEMO)
    if (
        task["conversationId"] != header["conversation"]
        or any(row.get("owner") == task["id"] for row in facts["tasks"])
        or key is not None
        and any(
            row["id"] != task["id"] and row.get("memos", {}).get(MEMO) == key
            for row in facts["tasks"]
        )
    ):
        raise ResolutionError("incompatible")
    if (
        witness.source == "journal"
        and facts["progress"] is not None
        and facts["progress"]["value"]
    ):
        # The journal rejected before dispatch, but the tool recorded an execution epoch.
        raise ResolutionError("incompatible")
    match_attempt(
        storage,
        header,
        task,
        evidence.call,
        witness,
        require_active=True,
    )
    return witness.decision


def match_attempt(
    storage: Storage,
    header: Tree,
    task: Tree,
    call: AgentToolCall,
    witness: Witness,
    *,
    require_active: bool,
) -> None:
    """Bind the export to the original source even after its run ends."""
    try:
        root, entry_id, request_id = _submission(
            storage, header, task["owner"], require_active=require_active
        )
        found = storage.entry(EntryId(entry_id))
        if found is None:
            raise ResolutionError("incompatible")
        seed = found.entry.to_tree()
        if seed["conversationId"] != task["conversationId"]:
            raise ResolutionError("incompatible")
        expected = {
            "store": header["path"],
            "workspace": header["workspace"],
            "root": root,
            "initial_entry": entry_id,
            "initial_digest": fingerprint(seed),
            "request_id": request_id,
            "conversation": task["conversationId"],
            "parent": task["owner"],
            "task": task["id"],
            "assistant": safe_integer(task["input"]["assistant"]),
            "call_id": call.provider_correlation_id,
            "tool": call.tool_name,
            "key": _memo(task),
        }
    except (ValueError, KeyError, TypeError, IndexError):
        raise ResolutionError("incompatible") from None
    if witness.attempt.thaw() != expected:
        raise ResolutionError("incompatible")
