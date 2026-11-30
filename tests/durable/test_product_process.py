"""Public async factory hard-kill/reopen with independent fake effect ledger."""

import asyncio
import json
import os
import select
import shlex
import signal
import sqlite3
import sys
import threading
from contextlib import closing, contextmanager
from pathlib import Path

import pytest
from generation_support import Wire
from sqlite_child_support import Child
from test_product_session import profile
from test_tool_lifecycle import independent_opener

from pipy_harness.native.durable import sqlite
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.tool_output_values import INTERRUPTED_TEXT
from pipy_harness.native.durable.tool_values import receipt
from pipy_harness.native.tools import bash
from pipy_harness.sdk import (
    create_durable_product_session,
    open_durable_product_session,
)

SUPPORT = str(Path(__file__).parent)
PROGRAM = r"""
import asyncio
from pathlib import Path
sys.path.insert(0,sys.argv[2])
from generation_support import SPEC
from tool_support import CountedWire,Keyed,counts,database
from pipy_harness.sdk import DurableProviderProfile,create_durable_product_session
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.durable import sqlite,generation
from pipy_harness.native.durable.generation_transport import owned_call
root=Path(sys.argv[1]);cut=sys.argv[3];database(root)
def barrier(stage):
    say(stage,counts=counts(root))
    assert command()=='release'
class Wire(CountedWire):
    def post_json(self,*a,**kw):
        if cut=='provider-inflight':
            # Count a real accepted fake transport invocation independently.
            import sqlite3
            with sqlite3.connect(root/'effects.sqlite') as db: db.execute('INSERT INTO providers VALUES (?)',('inflight',))
            barrier(cut)
        return super().post_json(*a,**kw)
ports=[Keyed(root,name,barrier=barrier,cut='effect' if cut=='effect' and name=='keyed' else '') for name in ('keyed','later')]
registry={p.definition.name:ToolRegistration(p,'fixture.'+p.definition.name,'1') for p in ports}
wire=Wire(root)
profile=DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
original=generation.execute_provider
async def response(*a,**kw):
    result=await original(*a,**kw)
    if cut=='response-before-receipt': await owned_call(lambda:barrier(cut))
    return result
generation.execute_provider=response
armed=False
def committed(db):
    if not armed:return
    rows=[sqlite._decode(r[0]) for r in db.execute('SELECT record FROM tasks')]
    for row in rows:
        state=row['state'];phase=state.get('checkpoint',{}).get('phase')
        chosen=(
            cut=='admission' and row['kind']=='pi.generation' and state['status']=='pending' and phase=='prepare'
            or cut=='provider-receipt' and row['kind']=='pi.generation' and state['status']=='running' and phase=='settle'
            or cut=='assistant' and row['kind']=='pi.generation' and state['status']=='waiting'
            or cut=='tool-intent' and row['kind']=='pi.tool' and state['status']=='running' and phase=='execute'
            or cut=='tool-receipt' and row['kind']=='pi.tool' and state['status']=='running' and phase=='settle'
            or cut=='final' and row['kind']=='pi.generation' and state['status']=='terminal')
        if chosen:barrier(cut)
sqlite._after_commit=committed
async def main():
    global armed
    product=await create_durable_product_session(root/'product.sqlite',workspace=root,profile=profile,tools=registry)
    armed=True
    await product.submit('input')
    await product.resume()
    raise AssertionError('required kill barrier absent')
asyncio.run(main())
"""

REOPEN = r"""
import asyncio
from pathlib import Path
sys.path.insert(0,sys.argv[2])
from generation_support import SPEC
from tool_support import CountedWire,Keyed,counts
from pipy_harness.sdk import DurableProviderProfile,DurableProductError,open_durable_product_session
from pipy_harness.native.durable.tool_execution import ToolRegistration
root=Path(sys.argv[1]);cut=sys.argv[3]
ports=[Keyed(root,name) for name in ('keyed','later')]
registry={p.definition.name:ToolRegistration(p,'fixture.'+p.definition.name,'1') for p in ports}
wire=CountedWire(root)
profile=DurableProviderProfile(SPEC,auth_path=root/'auth.json',env={},runtime_api_key='fixture-key',http_client=wire)
async def main():
    before=counts(root)
    product=await open_durable_product_session(root/'product.sqlite',workspace=root,profile=profile,tools=registry)
    assert product._scheduler is None and counts(root)==before
    try:
        try:await product.submit('must never be accepted again')
        except DurableProductError as e:assert e.code=='already_admitted'
        else:raise AssertionError('repeated input accepted')
        result=await product.resume()
        assert result.status=='terminal' and result.inspection.outcome=='completed'
        assert len(result.completed.messages)==5 and len(result.completed.rounds)==1
        assert len(result.completed.usage.thaw()['settlements'])==2
        finished=counts(root)
        again=await product.resume()
        assert again.completed.messages==result.completed.messages and counts(root)==finished
        return before,finished,result.task_id
    finally:await product.close()
before,finished,task=asyncio.run(main())
assert not list(root.rglob('*.jsonl'))
say('reopened',before=before,counts=finished,task=task)
"""


def interrupted_authority(root, cut):
    """Capture the actual killed execute and its independent effect prefix."""
    if cut not in ("tool-intent", "effect"):
        return None
    with closing(sqlite3.connect(root / "product.sqlite")) as db:
        tasks = [
            sqlite._decode(row[0]) for row in db.execute("SELECT record FROM tasks")
        ]
    execute = [
        task
        for task in tasks
        if task["kind"] == "pi.tool"
        and task["state"].get("checkpoint", {}).get("phase") == "execute"
    ]
    assert len(execute) == 1
    child = execute[0]
    intent = child["state"]["checkpoint"]["intent"]
    return {
        "task_id": child["id"],
        "intent": intent,
        "effects": interrupted_effects(root, intent["key"]),
    }


def interrupted_effects(root, key):
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        return {
            "calls": db.execute(
                "SELECT name,key,args FROM calls WHERE key=?", (key,)
            ).fetchall(),
            "applications": db.execute(
                "SELECT key,args FROM applications WHERE key=?", (key,)
            ).fetchall(),
            "prepares": db.execute(
                "SELECT name FROM prepares WHERE name='keyed'"
            ).fetchall(),
        }


def assert_interrupted_recovery(root, authority):
    if authority is None:
        return None
    with closing(sqlite3.connect(root / "product.sqlite")) as db:
        tasks = [
            sqlite._decode(row[0]) for row in db.execute("SELECT record FROM tasks")
        ]
        entries = [
            sqlite._decode(row[0]) for row in db.execute("SELECT record FROM entries")
        ]
    child = next(task for task in tasks if task["id"] == authority["task_id"])
    outcome = child["state"]["outcome"]
    assert child["state"]["status"] == "terminal"
    assert outcome["status"] == "failed"
    assert outcome["error"] == {"message": INTERRUPTED_TEXT}
    entry = next(row for row in entries if row["id"] == outcome["result"]["entryId"])
    assert set(entry["data"]) == {"nativeToolReceipt"}
    saved = entry["data"]["nativeToolReceipt"]
    receipt(saved)  # The actual committed carrier, never a reconstructed receipt.
    assert saved["version"] == 2 and saved["intent"] == authority["intent"]
    full = saved["nativeToolOutput"]
    assert full["version"] == 2 and full["ending"] == "interrupted"
    assert full["recovery"]["reason"] == "interrupted"
    decoded = decode_canonical(full["outcome"])
    assert decoded.result.is_error and not decoded.result.terminate
    assert decoded.interruption.value == "settled"
    assert not decoded.cancelled and not decoded.malformed_arguments
    assert decoded.execution_seconds is None
    assert INTERRUPTED_TEXT in decode_canonical(entry["model"][0]).content.value
    assert interrupted_effects(root, authority["intent"]["key"]) == authority["effects"]
    assert len(authority["effects"]["prepares"]) == 1
    return {"authority": authority, "actual_receipt": saved, "outcome": outcome}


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
def test_public_hard_kill_exact_reopen_finishes_without_forged_effects(tmp_path, cut):
    with Child(PROGRAM, str(tmp_path), SUPPORT, cut, home=tmp_path) as child:
        before = child.expect(cut)
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
        killed = child.evidence()
    authority = interrupted_authority(tmp_path, cut)
    with Child(REOPEN, str(tmp_path), SUPPORT, cut, home=tmp_path) as child:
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
    (tmp_path / "public-kill-proof.json").write_text(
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


# The shell waits for this one grandchild. Only the test owns the effect writer.
# EOF on the other pipe proves this invocation's writer closed, independently
# of PID reuse or an OS-specific zombie reaping delay.
_EFFECT_CHILD = """
import json, os, select
def nonblocking(path, flags):
    return os.open(path, flags | os.O_NONBLOCK)
with open('starts', 'ab') as starts:
    starts.write(b'x')
with open('effect-gate', 'rb', buffering=0, opener=nonblocking) as gate, open('ready', 'wb', buffering=0, opener=nonblocking) as ready:
    ready.write(json.dumps([os.getpid(), os.getppid(), os.getpgrp()]).encode())
    if select.select([gate], [], [], 45)[0] and gate.read(1) == b'x':
        with open('marker', 'ab') as marker:
            marker.write(b'x')
"""


class _BashWire(Wire):
    def post_json(self, url, **kwargs):
        self.tool_calls = (
            ()
            if any(m["role"] == "tool" for m in kwargs["body"]["messages"])
            else ("bash",)
        )
        response = super().post_json(url, **kwargs)
        if self.tool_calls:
            command = (
                shlex.join([sys.executable, "-I", "-c", _EFFECT_CHILD]) + " & wait"
            )
            function = response.body["choices"][0]["message"]["tool_calls"][0][
                "function"
            ]
            function["arguments"] = json.dumps({"command": command})
        return response


@contextmanager
def _effect_pipes(root):
    for name in ("ready", "effect-gate"):
        os.mkfifo(root / name)
    with open(root / "ready", "rb", buffering=0, opener=_nonblocking) as ready:
        # Bootstrap the writer before the grandchild opens its own reader.
        with open(root / "effect-gate", "rb", opener=_nonblocking):
            writer = open(root / "effect-gate", "wb", buffering=0, opener=_nonblocking)
        with writer:
            yield ready, writer


def _nonblocking(path, flags):
    return os.open(path, flags | os.O_NONBLOCK)


def _pipe_read(pipe):
    assert select.select([pipe], [], [], 15)[0], "tool process barrier timed out"
    return os.read(pipe.fileno(), 4096)


async def _bash_product(root, *, reopen=False):
    factory = open_durable_product_session if reopen else create_durable_product_session
    return await factory(
        root / "product.sqlite", workspace=root, profile=profile(root, _BashWire())
    )


@pytest.mark.parametrize("stream_fault", [False, True], ids=["close", "read-error"])
def test_close_joins_bash_group_before_releasing_store(
    tmp_path, monkeypatch, stream_fault
):
    finalizer, release = threading.Event(), threading.Event()
    events = []
    invoke = bash.BashTool.invoke

    def held_exit(self, request, context):
        events.append("handler-enter")
        try:
            return invoke(self, request, context)
        finally:
            assert context.cancel_event.is_set()
            events.append("signal")
            finalizer.set()
            assert release.wait(30)
            events.append("handler-exit")

    monkeypatch.setattr(bash.BashTool, "invoke", held_exit)
    if stream_fault:

        def failed_read(*args, cancel_event, **kwargs):
            assert cancel_event.wait(30)
            raise OSError("injected output read failure")

        monkeypatch.setattr(bash, "_read_output_phase", failed_read)

    async def scenario(ready, effect):
        product = await _bash_product(tmp_path)
        await product.submit("input")
        run = asyncio.create_task(product.resume())
        try:
            grandchild, shell, group = json.loads(
                await asyncio.to_thread(_pipe_read, ready)
            )
            assert shell == group and grandchild != shell
            close = asyncio.create_task(product.close())
            assert await asyncio.to_thread(finalizer.wait, 15)
            with pytest.raises(ChildProcessError):
                os.waitpid(shell, os.WNOHANG)
            assert await asyncio.to_thread(_pipe_read, ready) == b""
            with pytest.raises(BrokenPipeError):
                effect.write(b"x")
            assert not close.done()
            await asyncio.to_thread(
                independent_opener,
                tmp_path / "product.sqlite",
                tmp_path,
                "bash-finalizer",
                "refused",
            )
            events.append("storage-held")
            release.set()
            await close
            await asyncio.to_thread(
                independent_opener,
                tmp_path / "product.sqlite",
                tmp_path,
                "bash-closed",
                "opened",
            )
            events.append("storage-released")
            assert events == [
                "handler-enter",
                "signal",
                "storage-held",
                "handler-exit",
                "storage-released",
            ]
            assert not (tmp_path / "marker").exists()
            (tmp_path / "bash-close.json").write_text(
                json.dumps(
                    {
                        "events": events,
                        "shell": shell,
                        "grandchild": grandchild,
                        "pgid": group,
                        "waitpid": "ECHILD",
                        "effect_write": "EPIPE",
                        "stream_fault": stream_fault,
                    },
                    indent=2,
                )
            )
        finally:
            effect.close()
            release.set()
            await product.close()
            await asyncio.gather(run, return_exceptions=True)

    with _effect_pipes(tmp_path) as pipes:
        asyncio.run(asyncio.wait_for(scenario(*pipes), 45))


def test_host_death_leaves_live_bash_effect_and_uncertain_receipt(tmp_path):
    program = """
import asyncio
from pathlib import Path
from test_product_process import _bash_product
async def main():
    product = await _bash_product(Path(sys.argv[1]))
    await product.submit("input")
    await product.resume()
asyncio.run(main())
"""
    with _effect_pipes(tmp_path) as (ready, effect):
        with Child(program, str(tmp_path), home=tmp_path) as host:
            grandchild, shell, group = json.loads(_pipe_read(ready))
            assert shell == group and grandchild != shell and group != host.group
            host.kill_child_only()
            assert host.wait() == -signal.SIGKILL
        independent_opener(tmp_path / "product.sqlite", tmp_path, "host-dead", "opened")
        assert not (tmp_path / "marker").exists()
        assert effect.write(b"x") == 1
        assert _pipe_read(ready) == b""
        assert (tmp_path / "marker").read_bytes() == b"x"

    async def recover():
        async with await _bash_product(tmp_path, reopen=True) as product:
            result = await product.resume()
            messages = [row.decode() for row in result.completed.messages]
            assert result.status == "terminal"
            assert len(messages) == 4 and messages[2].is_error
            assert INTERRUPTED_TEXT in messages[2].content.value
            return result.completed.messages

    first = asyncio.run(recover())
    assert asyncio.run(recover()) == first
    with closing(sqlite3.connect(tmp_path / "product.sqlite")) as db:
        entries = (
            sqlite._decode(row[0]) for row in db.execute("SELECT record FROM entries")
        )
        (saved,) = (
            entry["data"]["nativeToolReceipt"]
            for entry in entries
            if "nativeToolReceipt" in (entry.get("data") or {})
        )
    receipt(saved)
    assert saved["nativeToolOutput"]["ending"] == "interrupted"
    (tmp_path / "bash-crash.json").write_text(
        json.dumps(
            {
                "host": host.evidence(),
                "shell": shell,
                "grandchild": grandchild,
                "pgid": group,
                "lease_reacquired_before_effect": True,
                "marker": (tmp_path / "marker").read_text(),
                "starts": (tmp_path / "starts").read_text(),
                "recovery": saved["nativeToolOutput"]["recovery"],
            },
            indent=2,
        )
    )
    assert (
        (tmp_path / "starts").read_bytes() == (tmp_path / "marker").read_bytes() == b"x"
    )
