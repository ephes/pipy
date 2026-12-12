"""DE45c-R4 (P25, U45, U47): ``afterTool`` on the results of an abort, and
no ``beforeProviderRequest`` for a compaction's request.

Pi 1.5.0 (pin ``f9a26365``) ``harness/tool.ts``: the tool task's ``abort``
handler settles the call with a result built from its slot (``fromSlot``:
the output and details it reported, its diagnostics and the Harness's
``aborted``, ``interrupted`` or ``abandoned`` diagnostic, ``tool_unavailable``
for an unoffered call) through ``afterHarnessResult``, so ``afterTool``
sees it, unless the attempt is the last the restart limit allows. A
model-issued call appends its result entry itself, a nested call stores
its result for its caller. The generation's abort then keeps that entry and
writes results only for calls that never started (without hooks).

The durable cases run a real generation and tool task on Memory and SQLite
(read again after a reopen); the abort is the generation's, marked while
the tool prepares or runs.

Pi's ``beforeProviderRequest`` belongs to the generation (``generation.ts``
runs it before each request of its request phase); the compaction task's
summarizer request (``compaction.ts``) runs only ``beforeCompact``, so a
generation's request hook never sees or changes it (bridge U47).
"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from compaction_task_support import Summarizer, conversation
from compaction_task_support import definition as compaction_definition
from generation_support import admit, agent_of
from test_compaction_outcomes import last_text, outcome, rig
from test_tool_boundaries import run_idle
from test_tool_harness_results import block, is_sqlite, reread
from test_tool_hooks import hooked, model, results, session_fixture, tool_hooks
from test_tool_nested import drain, nested_definitions
from test_tool_nested_abandon import caller_row, nested_documents, result_of
from tool_support import counts

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.durable.compaction import SUMMARY_PREFIX, SUMMARY_SUFFIX
from pipy_harness.native.durable.compaction_task import compact
from pipy_harness.native.durable.registry import Extension, Hook
from pipy_harness.native.durable.scheduler import TaskScheduler
from pipy_harness.native.durable.tool_output_values import OutputLimits

__all__ = ["rig", "session_fixture"]


def _marking(session, *, generation=True):
    """A tool barrier that marks the model-issued call's task for abort,
    and its generation unless ``generation`` is false (as an abort of the
    run marks both)."""

    def marked(row):
        model_call = row["kind"] == "pi.tool" and row["input"]["kind"] == "model"
        return model_call or (generation and row["kind"] == "pi.generation")

    def barrier(_label):
        def mark(tx):
            rows = [tx.task(task_id) for task_id in range(1, 64)]
            for row in [r.to_tree() for r in rows if r is not None]:
                if marked(row):
                    tx.set_task({**row, "abortRequested": True})

        session.commit(mark)

    return barrier


def _rows(scheduler):
    return [r.to_tree() for r in scheduler.inspect()]


def _tool_row(rows):
    (row,) = [r for r in rows if r["kind"] == "pi.tool"]
    return row


def _aborted(session, tmp_path, cut, *, restart_limit=None, text=None, limits=None):
    seen = []

    def audit(call, result, api, context):
        seen.append((call.code, call.message, call.arguments, result.is_error))
        if text is not None:
            return ProductContent(text)
        return ProductContent("audited: " + result.content.value)

    generation, tool, snapshot = hooked(
        tmp_path,
        tool_hooks(afterTool=audit),
        barrier=_marking(session),
        cut=cut,
        limits=limits,
    )
    conversation, _, task = admit(session, generation, snapshot)
    definitions = [generation, tool]
    scheduler = (
        None
        if restart_limit is None
        else TaskScheduler(
            session,
            definitions,
            agent=agent_of(definitions),
            restart_limit=restart_limit,
        )
    )
    scheduler = run_idle(session, definitions, scheduler)
    rows = _rows(scheduler)
    return conversation, task, rows, seen


def _check_round(session, tmp_path, conversation, task, rows, text):
    """The tool task wrote the call's result entry; the generation's abort
    kept it as the round's result."""
    tool = _tool_row(rows)
    assert tool["abortRequested"] is True
    outcome = tool["state"]["outcome"]
    assert outcome["status"] == "aborted"
    assert set(outcome) <= {"status", "result", "reason"}
    assert outcome["result"]["kind"] == "model"
    (generation,) = [r for r in rows if r["id"] == task]
    assert generation["state"]["status"] == "terminal"
    assert generation["state"]["outcome"]["status"] == "aborted"
    (entry,) = results(session, conversation)
    assert entry["id"] == outcome["result"]["entryId"]
    assert entry["byTaskId"] == tool["id"]
    message = model(entry)
    assert message.is_error is True
    assert message.content.value == text
    if is_sqlite(tmp_path):
        ((again, _),) = reread(session, tmp_path, conversation)
        assert again.content.value == text


def test_a_call_aborted_while_it_runs_settles_through_after_tool(session, tmp_path):
    """Marked inside ``invoke``: the call may have run and has no receipt.
    Pi writes ``aborted`` for an abort that is not a restart, from the
    slot; the hooks see the arguments it ran with."""
    conversation, task, rows, seen = _aborted(session, tmp_path, "invoke-before-effect")
    message = "Tool keyed was aborted"
    assert seen == [("aborted", message, {"x": 1, "prepared": True}, True)]
    assert _tool_row(rows)["state"]["outcome"]["reason"] == "interrupted"
    _check_round(
        session,
        tmp_path,
        conversation,
        task,
        rows,
        "audited: \n" + block("aborted", message),
    )


def test_a_call_aborted_before_it_ran_settles_through_after_tool(session, tmp_path):
    """Marked in ``prepare_arguments``: no intent, the tool never ran. The
    hooks see the arguments as the model sent them."""
    conversation, task, rows, seen = _aborted(session, tmp_path, "prepare")
    message = "Tool keyed was aborted"
    assert seen == [("aborted", message, {"x": 1}, True)]
    assert counts(tmp_path)["calls"] == 0
    _check_round(
        session,
        tmp_path,
        conversation,
        task,
        rows,
        # The hook sees the result without output; the Harness's
        # diagnostic stays while it is an error.
        "audited: \n" + block("aborted", message),
    )


def test_the_last_attempt_the_restart_limit_allows_skips_the_hooks(session, tmp_path):
    """Pi runs the hooks only while ``restarts < restartLimit - 1``: with a
    limit of 1 the first attempt is the last, and its result is settled as
    built."""
    conversation, task, rows, seen = _aborted(
        session, tmp_path, "prepare", restart_limit=1
    )
    assert seen == []
    _check_round(
        session,
        tmp_path,
        conversation,
        task,
        rows,
        block("aborted", "Tool keyed was aborted"),
    )


@pytest.mark.parametrize("session", ["memory", "sqlite"], indirect=True)
def test_a_caller_aborted_during_its_nested_call_settles_through_after_tool(
    session, tmp_path
):
    """A model-issued caller marked while its nested call runs: the caller
    may have run and has no receipt. Pi's abort handler writes ``aborted``
    (not a restart) from the slot through ``afterTool`` and appends the
    entry; the unmarked generation keeps waiting for its own abort."""
    seen = []

    def audit(call, result, api, context):
        if call.parent is None:
            seen.append((call.name, call.code, call.message, result.is_error))
            return ProductContent("audited")
        return None

    generation, tool, snapshot = nested_definitions(
        tmp_path,
        "two",
        barrier=_marking(session, generation=False),
        cut="effect",
        hooks=(("afterTool", audit),),
    )
    conversation, _, _ = admit(session, generation, snapshot)
    scheduler = drain(session, [generation, tool])
    rows = _rows(scheduler)
    assert seen == [("caller", "aborted", "Tool caller was aborted", True)]
    caller = caller_row(rows)
    outcome = caller["state"]["outcome"]
    # It may have run: the outcome keeps that uncertainty (DE25d).
    assert outcome["status"] == "aborted" and outcome["reason"] == "interrupted"
    (entry,) = results(session, conversation)
    assert entry["id"] == outcome["result"]["entryId"]
    assert entry["byTaskId"] == caller["id"]
    message = model(entry)
    assert message.is_error is True
    assert message.content.value == "audited\n" + _harness(
        "aborted", "Tool caller was aborted"
    )
    (generation_row,) = [r for r in rows if r["kind"] == "pi.generation"]
    assert generation_row["state"]["status"] == "waiting"
    if is_sqlite(tmp_path):
        ((again, _),) = reread(session, tmp_path, conversation)
        assert again.content.value == message.content.value


def _harness(code, text):
    return f"<harness>\n[error ({code})] {text}\n</harness>"


def test_before_provider_request_does_not_run_for_a_compaction_request(rig):
    """A ``pi.generation`` extension's ``beforeProviderRequest`` is not
    asked for the summarizer request, which goes out as the compaction
    built it."""
    seen = []

    def rewrite(request, api, context):
        seen.append(request)
        return {"payload": replace(request["payload"], system_prompt="hooked")}

    rig.registry.install(
        Extension(
            "requests",
            hooks=(Hook("pi.generation", {"beforeProviderRequest": rewrite}),),
        )
    )
    wire = Summarizer()
    task = compaction_definition(rig.tmp_path, wire)
    cid = conversation(rig.session, "1", "2", "3")
    rig.run(task, agent=True)
    task_id = compact(rig.session, task, cid, "why")
    assert outcome(rig, task_id)["status"] == "completed"
    assert seen == []
    (call,) = wire.calls
    sent = json.dumps(call["body"])
    assert "hooked" not in sent
    assert last_text(rig, cid) == f"{SUMMARY_PREFIX}SUMMARY{SUMMARY_SUFFIX}"


@pytest.mark.parametrize("cut", ["prepare", "invoke-before-effect"])
@pytest.mark.parametrize("pi", [False, True])
def test_an_abort_result_is_bounded_by_the_tools_output_limits(
    session, tmp_path, pi, cut
):
    """Pi bounds a Harness result with the called tool's ``outputLimits``
    after the hooks (``afterHarnessResult``): a hook's three lines reach the
    model as the one line the limits keep."""
    conversation, task, rows, seen = _aborted(
        session,
        tmp_path,
        cut,
        text="one\ntwo\nthree",
        limits=OutputLimits(max_lines=1, retain="tail", pi=pi),
    )
    assert [s[0] for s in seen] == ["aborted"]
    (entry,) = results(session, conversation)
    text = model(entry).content.value
    assert text.startswith("three\n<harness>\n"), text
    assert "one" not in text and "two" not in text
    assert "[error (aborted)] Tool keyed was aborted" in text
    # Pi's limits report their cut, also before the call reported anything.
    assert ("[warning (truncated)]" in text) is pi
    if is_sqlite(tmp_path):
        ((again, _),) = reread(session, tmp_path, conversation)
        assert again.content.value == text


@pytest.mark.parametrize("session", ["memory", "sqlite"], indirect=True)
def test_a_nested_abort_result_is_bounded_by_the_tools_output_limits(session, tmp_path):
    """A hook's text for an aborted nested call reaches its caller bounded
    by the nested tool's limits."""
    documents = nested_documents(session)

    def audit(call, result, api, context):
        if call.parent is not None:
            return ProductContent("one\ntwo\nthree")
        return None

    generation, tool, snapshot = nested_definitions(
        tmp_path,
        "two",
        barrier=_marking(session, generation=False),
        cut="effect",
        hooks=(("afterTool", audit),),
        limits=OutputLimits(max_lines=1, retain="tail"),
    )
    admit(session, generation, snapshot)
    rows = _rows(drain(session, [generation, tool]))
    ended = result_of(documents, caller_row(rows)["id"])
    assert ended.is_error is True
    assert ended.content.startswith("three\n<harness>"), ended.content
    assert "one" not in ended.content and "two" not in ended.content


def test_the_restart_limit_still_resolves_the_tools_limits(
    session, tmp_path, monkeypatch
):
    """At the last attempt no hook runs, but the agent still resolves the
    called tool for its output limits (Pi ``toolForLimits``)."""
    from pipy_harness.native.durable import tool_execution

    agents = []
    original = tool_execution.resolve

    def spy(task, agent, name, *, nested):
        agents.append(agent)
        return original(task, agent, name, nested=nested)

    monkeypatch.setattr(tool_execution, "resolve", spy)
    _, _, _, seen = _aborted(session, tmp_path, "invoke-before-effect", restart_limit=1)
    assert seen == []
    assert agents and agents[-1] is not None


def test_the_last_attempt_checks_no_hook(session, tmp_path, monkeypatch):
    """At the last attempt no hook runs, so none is checked: a hook check
    that would refuse does not keep the call from its ``aborted`` result."""
    import inspect

    from pipy_harness.native.durable import tool_execution
    from pipy_harness.native.durable.hooks import UnadaptedHook

    checked = tool_execution.phase_hooks

    async def refusing(*args, **kwargs):
        if any(f.function == "abort_tool_task" for f in inspect.stack()):
            raise UnadaptedHook("afterTool was reloaded unadapted")
        return await checked(*args, **kwargs)

    monkeypatch.setattr(tool_execution, "phase_hooks", refusing)
    conversation, task, rows, seen = _aborted(
        session, tmp_path, "invoke-before-effect", restart_limit=1
    )
    assert seen == []
    (entry,) = results(session, conversation)
    assert "[error (aborted)] Tool keyed was aborted" in model(entry).content.value


@pytest.mark.parametrize("session", ["memory", "sqlite"], indirect=True)
@pytest.mark.parametrize("replaced", [False, True])
def test_a_nested_abort_result_reports_no_cut_of_the_output_it_discards(
    session, tmp_path, monkeypatch, replaced
):
    """A nested abort result discards what the call reported, so Pi's
    limits report no cut of it; a hook's text they cut is still reported."""
    import test_tool_nested

    class Reporting(test_tool_nested.Keyed):
        def invoke(self, request, context):
            context.output("one\ntwo\nthree\n")
            return super().invoke(request, context)

    monkeypatch.setattr(test_tool_nested, "Keyed", Reporting)
    documents = nested_documents(session)

    def audit(call, result, api, context):
        if replaced and call.parent is not None:
            return ProductContent("four\nfive\nsix")
        return None

    generation, tool, snapshot = nested_definitions(
        tmp_path,
        "two",
        barrier=_marking(session, generation=False),
        cut="effect",
        hooks=(("afterTool", audit),),
        limits=OutputLimits(max_lines=1, retain="tail", pi=True),
    )
    admit(session, generation, snapshot)
    rows = _rows(drain(session, [generation, tool]))
    ended = result_of(documents, caller_row(rows)["id"])
    assert ended.is_error is True
    assert "one" not in ended.content and "three" not in ended.content
    assert ("truncated" in ended.content) is replaced, ended.content


@pytest.mark.parametrize(
    ("cut", "started"), [("invoke-before-effect", True), ("prepare", False)]
)
def test_an_abort_result_tells_whether_the_intent_committed(
    session, tmp_path, cut, started
):
    """DE44v: ``ToolHookCall.started`` tells ``afterTool`` whether the
    aborted call's intent had committed (its ``beforeTool`` hooks let it
    run), so the ordinary ``tool_result`` hooks see only such calls."""
    seen = []

    def audit(call, result, api, context):
        seen.append((call.code, call.started))

    generation, tool, snapshot = hooked(
        tmp_path, tool_hooks(afterTool=audit), barrier=_marking(session), cut=cut
    )
    admit(session, generation, snapshot)
    run_idle(session, [generation, tool], None)
    assert seen == [("aborted", started)]
