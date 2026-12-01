"""P16 observations for unprepared resolution and prepared request interruption.

No credential/material lookup, provider construction, migration or effects occur
here. Only retained synthetic records and public source codecs are consumed.
"""

from __future__ import annotations

import copy

from pipy_harness.native.agent.request import AgentProviderRequestSnapshot
from pipy_harness.native.durable.canonical_codec import decode_canonical

IDS = ("unprepared-current", "prepared-current")
FIELDS = {
    "phase",
    "before_requests",
    "committed",
    "input",
    "loaded_phase",
    "model",
    "thinking",
    "cutoff_consistent",
    "session_consistent",
    "unprepared_target",
}
POLICY = "prepared-interruption-current-model-v1"
MUTANTS = (
    "pre_effect",
    "cutoff",
    "loaded_phase",
    "model",
    "thinking",
    "session",
    "unprepared_target",
    "prepared_success",
)


def native_parts(value, d):
    capture, resumed = value["capture"], value["resumed"]
    before = resumed["before"][0]
    old = capture["task"]
    loaded = next(t for t in before["tasks"] if t["id"] == old["id"])
    d.require(
        d.same(loaded["state"]["checkpoint"], old["state"]["checkpoint"]),
        "P16 native checkpoint changed at open",
    )
    if value["id"] == "prepared-current":
        frame = old["state"]["checkpoint"]
        snapshot = decode_canonical(frame["payload"])
    else:
        entry = next(
            e for e in resumed["final"][0]["entries"] if e["kind"] == "pi.assistant"
        )
        frame = entry["data"]["receipt"]
        snapshot = decode_canonical(entry["data"]["request"])
    d.require(type(snapshot) is AgentProviderRequestSnapshot, "P16 native request DTO")
    return capture, resumed, old, loaded, frame, snapshot


def native_view(value, parent):
    d = parent.d
    capture, resumed, old, loaded, frame, snapshot = native_parts(value, d)
    entry = capture["independent"]["observed"]["stored"]["entry"]
    message = decode_canonical(entry["model"][0])
    prepared = value["id"] == "prepared-current"
    return {
        "phase": old["state"]["checkpoint"]["phase"],
        "before_requests": capture["before_requests"],
        "committed": d.same(old, capture["independent"]["observed"]["stored"]["task"]),
        "input": message.content.value,
        "loaded_phase": loaded["state"]["checkpoint"]["phase"],
        "model": [
            frame["settings"]["provider"],
            frame["settings"]["model"],
            None if prepared else frame["settings"]["api"],
        ],
        "thinking": frame["settings"]["thinking"],
        "cutoff_consistent": frame["identity"]["cutoff"] == capture["entry"]
        if prepared
        else None,
        "session_consistent": None
        if prepared
        else bool(snapshot.request.session_id)
        and resumed["final"][0]["provider"]["sessionId"] == snapshot.request.session_id,
        "unprepared_target": None
        if prepared
        else (
            "current"
            if len(resumed["requests"]) == 1
            and resumed["requests"][0]["url"].startswith(
                "https://fixture.invalid/current/"
            )
            else "other"
        ),
    }


def reference_view(value, parent):
    d = parent.d
    capture, resumed = value["capture"], value["resumed"]
    old = capture["task"]
    loaded = next(t for t in resumed["before"] if t["id"] == old["id"])
    entry = capture["independent"]["observed"]["stored"]["entry"]
    prepared = value["id"] == "prepared-current"
    d.require(
        d.same(loaded["state"]["checkpoint"], old["state"]["checkpoint"]),
        "P16 reference checkpoint changed at reopen",
    )
    if prepared:
        # Release 1.5 (bridge U04) charges the attempt that was in flight at host
        # death instead of resending it, so the prepared request's settings show
        # only in the stored checkpoint, and no request carries a session.
        d.require(not resumed["requests"], "P16 reference resent a prepared request")
        checkpoint = old["state"]["checkpoint"]
        model = [checkpoint["model"]["provider"], checkpoint["model"]["modelId"], None]
        thinking, session = checkpoint.get("thinkingLevel"), None
    else:
        request = resumed["requests"][0]
        model = [request["provider"], request["model"], request["api"]]
        thinking = request["options"].get("reasoning")
        session = (
            bool(request["options"].get("sessionId"))
            and resumed["provider"]["sessionId"] == request["options"]["sessionId"]
        )
    return {
        "phase": old["state"]["checkpoint"]["phase"],
        "before_requests": len(capture["requests"]),
        "committed": d.same(old, capture["independent"]["observed"]["stored"]["task"]),
        "input": entry["model"][0]["content"],
        "loaded_phase": loaded["state"]["checkpoint"]["phase"],
        "model": model,
        "thinking": thinking,
        "cutoff_consistent": old["state"]["checkpoint"]["cutoff"] == capture["entry"]
        if prepared
        else None,
        "session_consistent": session,
        "unprepared_target": None
        if prepared
        else (
            "current"
            if request["target"] == "https://fixture.invalid/current"
            else "other"
        ),
    }


def policy_valid(reference, native, parent, declared=(), used=None):
    """Check the prepared interruption and unprepared resolution against raw effects."""
    d = parent.d
    d.require(
        [v["id"] for v in reference] == list(IDS) == [v["id"] for v in native],
        "P16 profile cases",
    )
    for pi, py in zip(reference, native, strict=True):
        left, right = parent.o.contract.declared_mask(
            {pi["id"]: reference_view(pi, parent)},
            {py["id"]: native_view(py, parent)},
            declared,
            used,
        )
        if not d.same(left, right):
            return False
        resumed = pi["resumed"]
        generation = [t for t in resumed["after"] if t["kind"] == "pi.generation"]
        if pi["id"] == "prepared-current":
            # Release 1.5 (bridge U04): with retries off, the charged attempt ends
            # the run interrupted and no request is sent on reopen.
            if (
                not generation
                or resumed["requests"]
                or any(
                    t["state"]["status"] != "terminal"
                    or t["state"]["outcome"]["status"] != "failed"
                    or t["state"]["outcome"]["error"].get("detail")
                    != {"reason": "interrupted"}
                    for t in generation
                )
            ):
                return False
        elif (
            not generation
            or any(
                t["state"]["status"] != "terminal"
                or t["state"]["outcome"]["status"] != "completed"
                for t in generation
            )
            or len(resumed["requests"]) != 1
            or resumed["requests"][0]["target"] != "https://fixture.invalid/current"
        ):
            return False
        current = py["resumed"]
        prepared = py["id"] == "prepared-current"
        if current["code"] != int(prepared) or len(current["requests"]) != (
            0 if prepared else 1
        ):
            return False
        if prepared:
            final = next(
                t
                for t in current["final"][0]["tasks"]
                if t["id"] == py["capture"]["task"]["id"]
            )
            if final["state"]["outcome"]["error"].get("detail") != {
                "reason": "interrupted"
            }:
                return False
        if current["output"]["inspection"]["outcome"] != (
            "failed" if prepared else "completed"
        ):
            return False
    return True


def mutate(native, name):
    result = copy.deepcopy(native)
    unprepared, prepared = result
    if name == "pre_effect":
        prepared["capture"]["before_requests"] += 1
    elif name == "cutoff":
        prepared["capture"]["entry"] += 1
    elif name == "loaded_phase":
        prepared["resumed"]["before"][0]["tasks"][0]["state"]["checkpoint"]["phase"] = (
            "prepare"
        )
    elif name == "model":
        prepared["capture"]["task"]["state"]["checkpoint"]["settings"]["model"] += (
            "-other"
        )
    elif name == "thinking":
        prepared["capture"]["task"]["state"]["checkpoint"]["settings"]["thinking"] = (
            "high"
        )
    elif name == "session":
        unprepared["resumed"]["final"][0]["provider"]["sessionId"] += "-other"
    elif name == "unprepared_target":
        unprepared["resumed"]["requests"][0]["url"] = (
            "https://fixture.invalid/original/chat/completions"
        )
    elif name == "prepared_success":
        prepared["resumed"]["code"] = 0
        prepared["resumed"]["output"]["inspection"]["outcome"] = "completed"
    else:
        raise ValueError("Unknown P16 semantic control")
    return result
