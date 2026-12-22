"""Real CLI dispatch, SIGKILL and exact reopen with independent effect counts."""

import json
import signal

import pytest
from sqlite_child_support import Child
from test_product_process import (
    PROGRAM,
    REOPEN,
    SUPPORT,
    assert_interrupted_recovery,
    interrupted_authority,
)

# Reuse the actual native fake-wire/tools/SQLite cut fixtures, replacing only
# their former SDK entrypoint. Production still executes exclusively in Python.
CLI_PROGRAM = (
    PROGRAM.split("async def main():", 1)[0]
    + r"""
from contextlib import redirect_stdout
from pipy_harness.cli import main as cli_main
from pipy_harness import durable_cli
from pipy_harness import durable_product_store
event_stream=sys.stdout
def say(event,**fields):
    event_stream.write(json.dumps({'event':event,'pid':os.getpid(),**fields})+'\n');event_stream.flush()
durable_cli.build_profile=lambda _:profile
durable_product_store.builtin_registrations=lambda:registry
armed=True
with (root/'killed-cli-output.txt').open('w') as output,redirect_stdout(output):
    code=cli_main(['durable','start','--store',str(root/'product.sqlite'),'--workspace',str(root),
       '--provider','openai','--model','gpt-test','--prompt','input','--format','json'])
raise AssertionError('required kill barrier absent')
"""
)

CLI_REOPEN = (
    REOPEN.split("async def main():", 1)[0]
    + r"""
from contextlib import redirect_stdout
import io
from pipy_harness.cli import main as cli_main
from pipy_harness import durable_cli
from pipy_harness import durable_product_store
durable_cli.build_profile=lambda _:profile
durable_product_store.builtin_registrations=lambda:registry
base=['durable'];common=['--store',str(root/'product.sqlite'),'--workspace',str(root)]
family=['--provider','openai','--model','gpt-test']
def call(action,extra=(),profiled=True):
    output=io.StringIO()
    with redirect_stdout(output):
        code=cli_main([*base,action,*common,*(family if profiled else []),'--format','json',*extra])
    return code,json.loads(output.getvalue())
before=counts(root)
code,first=call('resume')
assert code==0 and first['inspection']['outcome']=='completed'
assert len(first['completed']['messages'])==5 and len(first['completed']['rounds'])==1
assert len(first['completed']['usage']['settlements'])==2
finished=counts(root)
code,again=call('resume',profiled=False)
assert code==0 and again['completed']['messages']==first['completed']['messages'] and counts(root)==finished
assert not list(root.rglob('*.jsonl'))
say('reopened',before=before,counts=finished,task=first['task_id'],output=first,again=again)
"""
)


def assert_interrupted_result_on_original_call(output, authority, entry_id):
    """Follow the killed tool's owner and call slot in this single-round fixture."""
    completed = output["completed"]
    assert completed["conversation_id"] == authority["conversation_id"]
    assert output["task_id"] == authority["generation_id"]
    call = authority["intent"]["call"]
    messages = completed["messages"]
    (assistant,) = [row for row in messages if row["entry_id"] == call["assistant"]]
    assert assistant["conversation_id"] == authority["conversation_id"]
    assert assistant["by_task_id"] == authority["generation_id"]
    calls = assistant["message"]["tool_calls"]
    (slot,) = [
        i
        for i, item in enumerate(calls)
        if item["provider_correlation_id"] == call["callId"]
    ]
    (tool_round,) = [
        row
        for row in completed["rounds"]
        if row["assistant_id"] == assistant["entry_id"]
    ]
    assert tool_round["result_ids"][slot] == entry_id
    assert sum(row["result_ids"].count(entry_id) for row in completed["rounds"]) == 1
    (result,) = [
        row
        for row in messages
        if row["message"]["role"] == "tool_result"
        and row["message"]["provider_correlation_id"] == call["callId"]
    ]
    assert [row for row in messages if row["by_task_id"] == authority["task_id"]] == [
        result
    ]
    assert result["conversation_id"] == authority["conversation_id"]
    assert result["entry_id"] == entry_id
    assert result["message"]["is_error"] is True
    assert result["tool_execution"]["ending"] == "interrupted"


@pytest.mark.parametrize(
    "cut",
    [
        "admission",
        "provider-inflight",
        "response-before-receipt",
        "provider-receipt",
        "assistant",
        "tool-intent",
        "effect",
        "tool-receipt",
        "final",
    ],
)
def test_actual_cli_hard_kill_reopen_recovery_and_reuse(tmp_path, cut):
    with Child(
        CLI_PROGRAM, str(tmp_path), SUPPORT, cut, home=tmp_path, sequential_rounds=True
    ) as child:
        before = child.expect(cut)
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
        killed = child.evidence()
    assert (tmp_path / "killed-cli-output.txt").read_text() == ""
    authority = interrupted_authority(tmp_path, cut)
    with Child(CLI_REOPEN, str(tmp_path), SUPPORT, cut, home=tmp_path) as child:
        result = child.expect("reopened")
        assert result["before"] == before["counts"]
        assert result["counts"] == {
            "calls": 1 if cut == "tool-intent" else 2,
            "applications": 1 if cut == "tool-intent" else 2,
            "prepares": 2,
            "providers": 3
            if cut in ("provider-inflight", "response-before-receipt")
            else 2,
        }
        assert child.wait() == 0
        child.wait_stdout_eof()
        reopened = child.evidence()
    interrupted = assert_interrupted_recovery(tmp_path, authority)
    if interrupted is not None:
        entry_id = interrupted["outcome"]["result"]["entryId"]
        for output in (result["output"], result["again"]):
            assert_interrupted_result_on_original_call(output, authority, entry_id)
        expected = 1 if cut == "effect" else 0
        assert len(authority["effects"]["calls"]) == expected
        assert len(authority["effects"]["applications"]) == expected
    (tmp_path / "cli-kill-proof.json").write_text(
        json.dumps(
            {
                "cut": cut,
                "before": before,
                "result": result,
                "killed": killed,
                "reopened": reopened,
                "interrupted_recovery": interrupted,
            },
            indent=2,
        )
    )
