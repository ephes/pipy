"""Public async factory hard-kill/reopen with independent fake effect ledger."""

import asyncio
import ctypes
import json
import os
import select
import shlex
import signal
import sqlite3
import sys
import threading
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from time import time_ns

import pytest
from cli_process_support import run_cli
from generation_support import Wire
from sqlite_child_support import Child
from test_product_session import profile
from test_tool_lifecycle import independent_opener

from pipy_harness.durable_product_api import open_reporting_product_session
from pipy_harness.native.durable import bash_guard, sqlite
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.report_lines import report_line
from pipy_harness.native.durable.tool_output_values import INTERRUPTED_TEXT
from pipy_harness.native.durable.tool_values import receipt
from pipy_harness.native.tools import bash
from pipy_harness.sdk import (
    DurableProductError,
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
        # After the final commit the run has answered: since DE19c a session
        # with tools admits the next input, so only a live run refuses it.
        if cut!='final':
            try:await product.submit('must never be accepted again', when_busy='reject')
            except DurableProductError as e:assert e.code=='busy'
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
        "conversation_id": child["conversationId"],
        "generation_id": child["owner"],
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
    with Child(
        PROGRAM, str(tmp_path), SUPPORT, cut, home=tmp_path, sequential_rounds=True
    ) as child:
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
import errno, json, os, select, sys
mode, shell = sys.argv[1], int(sys.argv[2])
if mode == 'wait':
    assert shell == os.getppid()
if mode == 'exec-drop':
    assert shell == os.getpid()  # The shell exec'd this writer.
if mode.startswith('detached'):
    os.setsid()
if mode in ('detached-drop', 'exec-drop', 'background'):
    records = os.stat('product.sqlite.lock')
    guard = os.stat('product.sqlite-wal-shm')
    matches = []
    for name in os.listdir('/dev/fd'):
        fd = int(name)
        try:
            info = os.fstat(fd)
        except OSError:
            continue
        assert not os.path.samestat(records, info)
        if os.path.samestat(guard, info):
            matches.append(fd)
    assert len(matches) == 1
    if mode in ('detached-drop', 'exec-drop'):
        os.close(matches[0])
    else:
        try:
            os.write(matches[0], b'stray redirect')
        except OSError as error:
            assert error.errno == errno.EBADF
        else:
            raise AssertionError('inherited guard allowed a write')
def nonblocking(path, flags):
    return os.open(path, flags | os.O_NONBLOCK)
with open('starts', 'ab') as starts:
    starts.write(b'x')
with open('effect-gate', 'rb', buffering=0, opener=nonblocking) as gate, open('ready', 'wb', buffering=0, opener=nonblocking) as ready:
    ready.write(json.dumps([os.getpid(), shell, os.getpgrp()]).encode())
    if select.select([gate], [], [], 45)[0] and gate.read(1) == b'x':
        with open('marker', 'ab') as marker:
            marker.write(b'x')
"""


class _BashWire(Wire):
    def __init__(self, mode):
        super().__init__()
        self.mode = mode

    def post_json(self, url, **kwargs):
        self.tool_calls = (
            ()
            if any(m["role"] == "tool" for m in kwargs["body"]["messages"])
            else ("bash",)
        )
        response = super().post_json(url, **kwargs)
        if self.tool_calls:
            command = shlex.join([sys.executable, "-I", "-c", _EFFECT_CHILD, self.mode])
            command += ' "$$"'
            if self.mode == "exec-drop":
                # The call's own shell becomes the writer and stays running.
                command = "exec " + command
            else:
                command += (
                    " & wait" if self.mode.endswith("wait") else " >/dev/null 2>&1 &"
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


def product_messages(result):
    return [row.decode() for row in result.completed.messages]


def _pipe_read(pipe):
    assert select.select([pipe], [], [], 15)[0], "tool process barrier timed out"
    return os.read(pipe.fileno(), 4096)


async def _bash_product(root, *, reopen=False, mode="wait"):
    factory = open_durable_product_session if reopen else create_durable_product_session
    return await factory(
        root / "product.sqlite", workspace=root, profile=profile(root, _BashWire(mode))
    )


async def _bash_product_reporting(root, reports):
    return await open_reporting_product_session(
        reports.append,
        root / "product.sqlite",
        workspace=root,
        profile=profile(root, _BashWire("wait")),
    )


async def _reopen_after_guard(root):
    # EOF on the writer's ready pipe can precede its last close (or shell exit).
    async with asyncio.timeout(15):
        while True:
            try:
                return await _bash_product(root, reopen=True)
            except DurableProductError as error:
                if error.code != "store_guard_held":
                    raise
            await asyncio.sleep(0.01)


def _kernel_start_clock():
    if sys.platform == "darwin":
        ticks = ctypes.CDLL(None).mach_absolute_time
        ticks.restype = ctypes.c_uint64
        return ticks()
    return int(time.clock_gettime(time.CLOCK_BOOTTIME) * os.sysconf("SC_CLK_TCK"))


def _witness_launch(patch, report):
    ns = time_ns()
    patch.setattr(bash_guard, "time_ns", lambda: ns)
    launch = bash._launch_shell

    def observed(shell, command, cwd, invocation, guard):
        # An exited but unreaped shell can already be invisible to getpgid on
        # Darwin. Stop it before the fixture command until its identity is read.
        before = _kernel_start_clock()
        proc = launch(shell, 'kill -STOP "$$"\n' + command, cwd, invocation, guard)
        _, status = os.waitpid(proc.pid, os.WUNTRACED)
        assert os.WIFSTOPPED(status) and os.WSTOPSIG(status) == signal.SIGSTOP
        try:
            start = bash_guard._process_start(proc.pid)
            assert before <= start <= _kernel_start_clock()
            date = datetime.fromtimestamp(ns // 10**9, timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%S"
            )
            report(
                dict(
                    invocation=invocation,
                    launched=f"{date}.{ns % 10**9:09d}Z",
                    shell_pid=proc.pid,
                    pgid=os.getpgid(proc.pid),
                    shell_start=start,
                )
            )
        except BaseException:
            proc.kill()
            proc.wait()
            raise
        os.kill(proc.pid, signal.SIGCONT)
        return proc

    patch.setattr(bash, "_launch_shell", observed)


def _assert_guard_diagnostic(message, launch, *, completed):
    assert "store guard is held" in message
    assert "records may be stale" in message
    assert "independently verify" in message and "retry" in message
    state = (
        "completed call. A background job may still be running"
        if completed
        else "no recorded completion. The call may have been cut off by a close or host death"
    )
    assert state in message
    for field in ("invocation", "launched", "shell_pid", "pgid", "shell_start"):
        assert f"{field}={launch[field]}" in message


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
            async with await _reopen_after_guard(tmp_path):
                pass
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


_BASH_HOST = """
import asyncio
from pathlib import Path
import pytest
from test_product_process import _bash_product, _witness_launch
async def main():
    _witness_launch(pytest.MonkeyPatch(), lambda fields: say("launch", **fields))
    product = await _bash_product(Path(sys.argv[1]), mode=sys.argv[2])
    await product.submit("input")
    result = await product.resume()
    assert result.status == "terminal"
    tool = result.completed.messages[2].decode()
    assert not tool.is_error, tool.content.value
    say("call-completed")
    assert command() == "exit"
asyncio.run(main())
"""


def test_host_death_leaves_live_bash_effect_and_uncertain_receipt(tmp_path):
    with _effect_pipes(tmp_path) as (ready, effect):
        with Child(_BASH_HOST, str(tmp_path), "wait", home=tmp_path) as host:
            grandchild, shell, group = json.loads(_pipe_read(ready))
            assert shell == group and grandchild != shell and group != host.group
            launch = host.expect("launch", timeout=15)
            assert launch["shell_pid"] == launch["pgid"] == shell
            host.kill_child_only()
            assert host.wait() == -signal.SIGKILL
        busy = independent_opener(
            tmp_path / "product.sqlite", tmp_path, "host-dead", "refused"
        )
        _assert_guard_diagnostic(busy["diagnostic"], launch, completed=False)
        assert not (tmp_path / "marker").exists()
        assert effect.write(b"x") == 1
        assert _pipe_read(ready) == b""
        assert (tmp_path / "marker").read_bytes() == b"x"

    async def recover():
        async with await _reopen_after_guard(tmp_path) as product:
            result = await product.resume()
            messages = [row.decode() for row in result.completed.messages]
            assert result.status == "terminal"
            assert len(messages) == 4 and messages[2].is_error
            assert INTERRUPTED_TEXT in messages[2].content.value
            return result.completed.messages

    first = asyncio.run(recover())
    saved = _one_bash_receipt(tmp_path)
    assert asyncio.run(recover()) == first
    assert _one_bash_receipt(tmp_path) == saved
    receipt(saved)
    assert saved["nativeToolOutput"]["ending"] == "interrupted"
    (tmp_path / "bash-crash.json").write_text(
        json.dumps(
            {
                "host": host.evidence(),
                "shell": shell,
                "grandchild": grandchild,
                "pgid": group,
                "guard_refusal_before_effect": busy["diagnostic"],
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


def _one_bash_receipt(tmp_path):
    with closing(sqlite3.connect(tmp_path / "product.sqlite")) as db:
        entries = (
            sqlite._decode(row[0]) for row in db.execute("SELECT record FROM entries")
        )
        (saved,) = (
            entry["data"]["nativeToolReceipt"]
            for entry in entries
            if "nativeToolReceipt" in (entry.get("data") or {})
        )
    return saved


@pytest.mark.parametrize("mode", ["detached-hold", "detached-drop"])
def test_detached_bash_writer_after_shell_exit_and_host_death(tmp_path, mode):
    with _effect_pipes(tmp_path) as (ready, effect):
        with Child(_BASH_HOST, str(tmp_path), mode, home=tmp_path) as host:
            writer, shell, group = json.loads(_pipe_read(ready))
            assert writer == group and group != shell and group != host.group
            launch = host.expect("launch", timeout=15)
            assert launch["shell_pid"] == launch["pgid"] == shell
            host.expect(
                "call-completed", timeout=15
            )  # bash waited for and reaped the shell
            host.kill_child_only()
            assert host.wait() == -signal.SIGKILL
        expected = "refused" if mode == "detached-hold" else "opened"
        observed = independent_opener(
            tmp_path / "product.sqlite", tmp_path, mode, expected
        )
        if expected == "refused":
            _assert_guard_diagnostic(observed["diagnostic"], launch, completed=True)
        assert not (tmp_path / "marker").exists()
        assert effect.write(b"x") == 1
        assert _pipe_read(ready) == b""
        assert (tmp_path / "marker").read_bytes() == b"x"
        asyncio.run(_reopen_then_close(tmp_path))


def test_bash_writer_dropping_guard_acts_after_takeover_and_stays_uncertain(
    tmp_path,
):
    """Pin the documented DE16/P10 limit, which Pi 1.5.0 shares.

    The running call's shell closes its guard copy and keeps running after host
    SIGKILL. Nothing refuses takeover. The new owner settles the call as
    interrupted and uncertain, then the old writer still acts while that owner
    holds the store. The writer's effect never becomes a second invocation.
    Pi has no store guard at all (see durable-tools.md, DE16i).
    """
    with _effect_pipes(tmp_path) as (ready, effect):
        with Child(_BASH_HOST, str(tmp_path), "exec-drop", home=tmp_path) as host:
            writer, shell, group = json.loads(_pipe_read(ready))
            assert writer == shell == group and group != host.group
            launch = host.expect("launch", timeout=15)
            assert launch["shell_pid"] == launch["pgid"] == shell
            host.kill_child_only()
            assert host.wait() == -signal.SIGKILL
        # The writer is still alive: no EOF on its ready pipe, no marker.
        assert not select.select([ready], [], [], 0)[0]
        assert not (tmp_path / "marker").exists()

        async def takeover():
            # First attempt, no guard retry: a dropped guard cannot refuse.
            async with await _bash_product(tmp_path, reopen=True) as product:
                result = await product.resume()
                messages = [row.decode() for row in result.completed.messages]
                assert result.status == "terminal"
                assert len(messages) == 4 and messages[2].is_error
                assert INTERRUPTED_TEXT in messages[2].content.value
                settled = _one_bash_receipt(tmp_path)
                owned = await asyncio.to_thread(
                    independent_opener,
                    tmp_path / "product.sqlite",
                    tmp_path,
                    "drop-owner-held",
                    "refused",
                )
                # The new owner's lock refuses, not a guard copy.
                assert "is owned by another process" in owned["diagnostic"]
                assert "store guard is held" not in owned["diagnostic"]
                # The old writer acts after takeover, under the new owner.
                assert effect.write(b"x") == 1
                assert await asyncio.to_thread(_pipe_read, ready) == b""
                assert (tmp_path / "marker").read_bytes() == b"x"
                assert _one_bash_receipt(tmp_path) == settled
                return result.completed.messages, settled

        first, saved = asyncio.run(takeover())

    async def again():
        async with await _bash_product(tmp_path, reopen=True) as product:
            return (await product.resume()).completed.messages

    assert asyncio.run(again()) == first
    assert _one_bash_receipt(tmp_path) == saved
    receipt(saved)
    assert saved["nativeToolOutput"]["ending"] == "interrupted"
    assert (
        (tmp_path / "starts").read_bytes() == (tmp_path / "marker").read_bytes() == b"x"
    )
    (tmp_path / "bash-drop-takeover.json").write_text(
        json.dumps(
            {
                "launch": launch,
                "writer": writer,
                "takeover": "first-attempt",
                "marker_after_takeover": True,
                "starts": (tmp_path / "starts").read_text(),
                "recovery": saved["nativeToolOutput"]["recovery"],
            },
            indent=2,
        )
    )


async def _reopen_then_close(root):
    async with await _reopen_after_guard(root):
        pass


def test_completed_bash_background_job_holds_guard_after_clean_close(
    tmp_path, monkeypatch
):
    launch = {}
    _witness_launch(monkeypatch, launch.update)

    async def scenario(ready, effect):
        async with await _bash_product(tmp_path, mode="background") as product:
            await product.submit("input")
            result = await asyncio.wait_for(product.resume(), 15)
            assert result.status == "terminal"
            assert not result.completed.messages[2].decode().is_error
            writer, shell, group = json.loads(
                await asyncio.to_thread(_pipe_read, ready)
            )
            assert writer != shell == group
        with pytest.raises(DurableProductError) as busy:
            async with await _bash_product(tmp_path, reopen=True):
                pass
        assert busy.value.code == "store_guard_held"
        assert launch["shell_pid"] == launch["pgid"] == shell
        _assert_guard_diagnostic(str(busy.value), launch, completed=True)
        cli = await asyncio.to_thread(
            run_cli,
            tmp_path / "cli",
            "guard-held",
            ["inspect", "--store", str(tmp_path / "product.sqlite")],
        )
        assert cli.returncode == 1 and not cli.stdout
        _assert_guard_diagnostic(cli.stderr.decode(), launch, completed=True)
        # An opener whose user reads the warning gets past the job.
        reports = []
        async with await _bash_product_reporting(tmp_path, reports) as product:
            assert not product_messages(await product.resume())[2].is_error
        assert [type(r.error) for r in reports] == [bash_guard.BackgroundBashJob]
        assert report_line(reports[0]) == (
            "A background process of an earlier bash call in this session is still "
            f"running and can still change files (process group {group})."
        )
        # The job keeps the guard it had; the new one is free.
        async with await _bash_product_reporting(tmp_path, reports):
            assert len(reports) == 1
        assert not (tmp_path / "marker").exists()
        assert effect.write(b"x") == 1
        assert await asyncio.to_thread(_pipe_read, ready) == b""
        await _reopen_then_close(tmp_path)
        assert (tmp_path / "marker").read_bytes() == b"x"

    with _effect_pipes(tmp_path) as pipes:
        asyncio.run(scenario(*pipes))


def test_a_call_cut_off_by_close_keeps_its_survivor_guarded(tmp_path):
    """The call never settled: what it left running keeps every opener out,
    also one that could warn."""

    async def scenario(ready, effect):
        async with await _bash_product(tmp_path, mode="detached-wait") as product:
            await product.submit("input")
            run = asyncio.create_task(product.resume())
            writer, shell, group = json.loads(
                await asyncio.to_thread(_pipe_read, ready)
            )
            assert writer == group != shell
        await asyncio.gather(run, return_exceptions=True)
        reports = []
        with pytest.raises(DurableProductError) as busy:
            await _bash_product_reporting(tmp_path, reports)
        assert busy.value.code == "store_guard_held" and not reports
        assert "no recorded completion" in str(busy.value)
        assert effect.write(b"x") == 1
        assert await asyncio.to_thread(_pipe_read, ready) == b""
        await _reopen_then_close(tmp_path)

    with _effect_pipes(tmp_path) as pipes:
        asyncio.run(asyncio.wait_for(scenario(*pipes), 45))


def test_bash_reopen_immediately_after_live_close(tmp_path):
    async def scenario(ready):
        async with await _bash_product(tmp_path) as product:
            await product.submit("input")
            run = asyncio.create_task(product.resume())
            writer, shell, group = json.loads(
                await asyncio.to_thread(_pipe_read, ready)
            )
            assert writer != shell == group
        try:
            await _reopen_then_close(tmp_path)
            assert await asyncio.to_thread(_pipe_read, ready) == b""
            assert not (tmp_path / "marker").exists()
        finally:
            await asyncio.gather(run, return_exceptions=True)

    with _effect_pipes(tmp_path) as (ready, _effect):
        asyncio.run(asyncio.wait_for(scenario(ready), 45))
