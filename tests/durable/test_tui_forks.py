"""DE42u1: a forked store in the durable TUI, ``/fork`` and ``/clone``.

A fork's completed view carries its ancestors' messages through the fork
entry (DE30f decision 27). The transcript feed paints them once as restored
history (Pi ``renderSessionItems``) and the fork's own facts through the
unchanged event projection. ``/clone`` forks at the newest
visible entry, ``/fork <entry-id>`` at that entry; the TUI then paints the
fork's view. The PTY case forks after prompt A, answers B on the fork and
reopens the store.
"""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import replace

import pytest
import test_legacy_seed as legacy
from generation_support import Wire
from test_initial_submission_identity import contents, stores  # noqa: F401
from test_product_session import profile, tools
from test_tui_process import LAUNCH, PRELUDE, TuiChild, screen_rows
from test_tui_transcript import Terminal, settled
from tool_support import CountedWire

from pipy_harness import durable_product_api as api
from pipy_harness import durable_tui
from pipy_harness.durable_tui import (
    FORK_USAGE,
    fork_refusal,
    fork_request,
)
from pipy_harness.native.durable.codec import OwnedJson
from pipy_harness.native.durable.completed_values import (
    CompletedDisplay,
    CompletedMessage,
    CompletedSnapshot,
    _inherit,
)
from pipy_harness.native.durable.product_values import IMPORTED_UNREPLAYABLE
from pipy_harness.native.local_shell_record import BASH_EXECUTION_KIND
from pipy_harness.native.ui.durable_transcript import (
    UNSUPPORTED_NOTICE,
    attach_transcript,
    viewer_feed,
)
from pipy_harness.sdk import DurableProductError

# -- the feed ------------------------------------------------------------------


async def run(product, feed, text):
    admitted = await product.submit(text)
    result = await product.resume()
    assert result.inspection.outcome == "completed"
    await settled(feed, admitted.generation_task_id)
    return admitted


async def record_bash(product, command):
    record = {
        "command": command,
        "output": command + " output\n",
        "exitCode": 0,
        "cancelled": False,
        "truncated": False,
    }
    return await product.commit(lambda tx: tx.append_entry(BASH_EXECUTION_KIND, record))


def users(terminal):
    return [row for row in terminal.rows() if row[0] == "user"]


def test_a_clone_paints_inherited_history_once_then_its_own_rows(tmp_path, stores):  # noqa: F811
    path = tmp_path / "session.sqlite"
    registry = tools(tmp_path)

    async def exercise():
        parent = Terminal(tmp_path)
        async with await api.create_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools=registry,
        ) as product:
            feed = attach_transcript(
                await product.observe_completed(), parent.sink, parent.transcript
            )
            await run(product, feed, "prompt A")
            feed.stop()
            parent_rows = parent.rows()
            assert len(parent.tool_rows()) == 2

            child = await product.clone()
            forked = Terminal(tmp_path)
            feed = attach_transcript(
                await product.observe_completed(), forked.sink, forked.transcript
            )
            assert feed.watch.snapshot.conversation_id == child
            # The inherited run is drawn as restored history: the prompt, its
            # tool calls with their results and the answer, once, in order.
            inherited = forked.rows()
            assert not feed.unsupported
            assert users(forked) == [("user", "prompt A")]
            assert len(forked.tool_rows()) == 2
            assert inherited[-1] == ("assistant", "done")
            assert [k for k, _ in inherited] == [k for k, _ in parent_rows]

            before = await contents(product)
            feed.apply(await feed.watch.drain())
            assert forked.rows() == inherited
            assert await contents(product) == before

            await run(product, feed, "prompt B")
            feed.apply(await feed.watch.drain())
            feed.stop()
            rows = forked.rows()
            assert rows[: len(inherited)] == inherited
            added = rows[len(inherited) :]
            assert added[0] == ("user", "prompt B") and added[-1] == (
                "assistant",
                "done",
            )
            assert users(forked) == [("user", "prompt A"), ("user", "prompt B")]
            assert len(forked.tool_rows()) == 2

        # Reopen: the product binds the fork and a fresh feed paints the same
        # rows once.
        reopened = Terminal(tmp_path)
        async with await api.open_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools=registry,
        ) as product:
            feed = attach_transcript(
                await product.observe_completed(), reopened.sink, reopened.transcript
            )
            assert feed.watch.snapshot.conversation_id == child
            feed.stop()
        assert reopened.rows() == rows

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_forks_at_an_entry_and_of_a_fork_paint_their_prefix(tmp_path, stores):  # noqa: F811
    path = tmp_path / "session.sqlite"

    async def exercise():
        async with await api.create_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, Wire()),
            tools={},
        ) as product:
            scratch = Terminal(tmp_path)
            feed = attach_transcript(
                await product.observe_completed(), scratch.sink, scratch.transcript
            )
            a = await run(product, feed, "prompt A")
            await run(product, feed, "prompt B")
            feed.stop()

            # A fork at A's input entry inherits only A's prompt.
            first = await product.fork(a.entry_id)
            at_a = Terminal(tmp_path)
            feed = attach_transcript(
                await product.observe_completed(), at_a.sink, at_a.transcript
            )
            assert at_a.rows() == [("user", "prompt A")]
            await run(product, feed, "prompt C")
            feed.stop()

            # A fork of that fork at the inherited entry: the grandparent's
            # prefix once, without the first fork's own run.
            second = await product.fork(a.entry_id)
            assert second != first
            nested = Terminal(tmp_path)
            feed = attach_transcript(
                await product.observe_completed(), nested.sink, nested.transcript
            )
            feed.stop()
            assert nested.rows() == [("user", "prompt A")]

            tree = await product.tree()
            assert [b.id for b in tree.path][-1] == second

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_displays_before_and_after_the_fork_are_drawn_at_their_place(
    tmp_path,
    stores,  # noqa: F811
):
    path = tmp_path / "session.sqlite"

    async def exercise():
        async with await api.create_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, Wire()),
            tools={},
        ) as product:
            scratch = Terminal(tmp_path)
            feed = attach_transcript(
                await product.observe_completed(), scratch.sink, scratch.transcript
            )
            await record_bash(product, "echo first")
            await run(product, feed, "prompt A")
            await record_bash(product, "echo second")
            feed.stop()

            await product.clone()
            forked = Terminal(tmp_path)
            feed = attach_transcript(
                await product.observe_completed(), forked.sink, forked.transcript
            )
            await record_bash(product, "echo third")
            await run(product, feed, "prompt B")
            feed.apply(await feed.watch.drain())
            feed.stop()
        text = [line for _, line in forked.rows()]
        order = [
            next(i for i, line in enumerate(text) if needle in line)
            for needle in (
                "echo first",
                "prompt A",
                "echo second",
                "echo third",
                "prompt B",
            )
        ]
        assert order == sorted(order)
        assert sum("echo second output" in line for line in text) == 1

        # The read-only viewer's feed paints the same rows.
        viewer = Terminal(tmp_path)
        async with await api.open_durable_product_session(
            path, workspace=tmp_path
        ) as product:
            watch = await product.observe_completed()
            snapshot = watch.snapshot
            watch.stop()
        viewed = viewer_feed(snapshot.conversation_id, viewer.sink, viewer.transcript)
        viewed.apply(snapshot)
        viewed.apply(snapshot)
        assert viewer.rows() == forked.rows()

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_an_inherited_message_after_an_own_one_is_refused_once(
    tmp_path,
    stores,  # noqa: F811
):
    path = tmp_path / "session.sqlite"

    async def exercise():
        async with await api.create_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, Wire()),
            tools={},
        ) as product:
            scratch = Terminal(tmp_path)
            feed = attach_transcript(
                await product.observe_completed(), scratch.sink, scratch.transcript
            )
            await run(product, feed, "prompt A")
            feed.stop()
            await product.clone()
            await product.submit("prompt B")
            watch = await product.observe_completed()
            snapshot = watch.snapshot
            watch.stop()
        messages = snapshot.messages
        own = [m for m in messages if m.conversation_id == snapshot.conversation_id]
        inherited = [m for m in messages if m not in own]
        broken = replace(snapshot, messages=(*own, *inherited))
        terminal = Terminal(tmp_path)
        feed = viewer_feed(snapshot.conversation_id, terminal.sink, terminal.transcript)
        feed.apply(broken)
        feed.apply(broken)
        assert feed.unsupported
        assert terminal.rows() == [("notice", UNSUPPORTED_NOTICE.splitlines()[0])]

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_an_inherited_prompt_shaped_like_a_shell_record_stays_a_prompt(
    tmp_path,
    stores,  # noqa: F811
):
    """A durable store records ``!`` runs as typed display entries; an
    inherited prompt is drawn as the prompt it is, whatever its text (the
    ordinary session's shell-record text, or one whose exit code no
    integer conversion takes)."""
    path = tmp_path / "session.sqlite"
    prompts = (
        "Ran `ls`\n(no output)",
        "Ran `ls`\n(no output)\n\nCommand exited with code " + "7" * 5000,
    )

    async def exercise():
        async with await api.create_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, Wire()),
            tools={},
        ) as product:
            scratch = Terminal(tmp_path)
            feed = attach_transcript(
                await product.observe_completed(), scratch.sink, scratch.transcript
            )
            for text in prompts:
                await run(product, feed, text)
            feed.stop()
            await product.clone()
            forked = Terminal(tmp_path)
            feed = attach_transcript(
                await product.observe_completed(), forked.sink, forked.transcript
            )
            feed.stop()
        assert not feed.unsupported and not forked.sink.render_failed
        assert users(forked) == [("user", "Ran `ls`")] * 2
        assert forked.tool_rows() == []
        assert forked.rows() == scratch.rows()

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_an_inherited_display_counts_only_the_kept_messages() -> None:
    """A display recorded while a tool round ran precedes the round's later
    result in committed order; a fork at the display keeps the call but not
    the result, so the display's place is after the kept messages only."""

    def message(entry_id):
        return CompletedMessage(1, entry_id, entry_id, None, OwnedJson({}))

    shell = CompletedDisplay(3, 3, BASH_EXECUTION_KIND, None, 3)
    parent = CompletedSnapshot(
        1, 0, None, tuple(message(i) for i in (1, 2, 4, 5)), (), (), None,
        displays=(shell,),
    )  # fmt: skip
    own = CompletedSnapshot(2, 0, None, (), (), (), None)
    forked = _inherit(parent, 3, own)
    assert [m.entry_id for m in forked.messages] == [1, 2]
    assert [(d.entry_id, d.after) for d in forked.displays] == [(3, 2)]
    # A fork of that fork keeps it there and the child's own display behind.
    child = CompletedSnapshot(
        2, 0, None, (replace(message(6), conversation_id=2),), (), (), None,
        displays=(replace(shell, entry_id=7, after=1),),
    )  # fmt: skip
    grandchild = _inherit(_inherit(parent, 3, child), 7, own)
    assert [(d.entry_id, d.after) for d in grandchild.displays] == [(3, 2), (7, 3)]


def test_a_fork_of_a_migrated_store_before_its_first_prompt(tmp_path) -> None:
    """The store has no entries until its first prompt seeds the imported
    history: ``/clone`` and ``/fork N`` refuse ``imported_history`` (the
    TUI's "send a prompt first"), not ``invalid_request``."""
    source, workspace = legacy.rich_tree(tmp_path)
    path = legacy.migrate(tmp_path, source, workspace)

    async def exercise():
        async with await api.open_durable_product_session(
            path,
            workspace=workspace,
            profile=legacy.profile(tmp_path, Wire()),
            tools={},
        ) as product:
            for call, entry_id in ((product.clone, None), (product.fork, 1)):
                args = () if entry_id is None else (entry_id,)
                with pytest.raises(DurableProductError) as refused:
                    await call(*args)
                assert refused.value.code == "imported_history"
                assert refused.value.reason is None
                line = fork_refusal(refused.value, entry_id)
                assert line is not None and line.startswith("Send a prompt first")

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_a_replaced_watch_is_not_kept_by_the_session(tmp_path, stores):  # noqa: F811
    """The TUI replaces its watch after each fork: the product keeps no
    watch that ended, so old snapshots are not retained until close."""

    async def exercise():
        async with await api.create_durable_product_session(
            tmp_path / "session.sqlite",
            workspace=tmp_path,
            profile=profile(tmp_path, Wire()),
            tools={},
        ) as product:
            first = await product.observe_completed()
            first.stop()
            await first.wait_closed()
            second = await product.observe_completed()
            assert product._watches == [second]
            second.stop()

    asyncio.run(asyncio.wait_for(exercise(), 60))


# -- commands ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("/clone", "clone"),
        ("  /clone ", "clone"),
        ("/fork", "select"),
        ("/fork 12", 12),
        (" /fork   7 ", 7),
        ("/fork x", "usage"),
        ("/fork 1 2", "usage"),
        ("/fork -3", "usage"),
        ("/fork 0", "usage"),
        pytest.param("/fork " + "9" * 17, "usage", id="17-digits"),
        pytest.param("/fork " + "9" * 4301, "usage", id="4301-digits"),
        pytest.param("/fork \u0661\u0662", "usage", id="arabic-indic-digits"),
        ("/fork " + "9" * 16, 9999999999999999),
        ("/clone 3", "usage"),
        ("/forked", None),
        ("/clones", None),
        ("fork", None),
        ("/tree", None),
    ],
)
def test_fork_request(line: str, expected: object) -> None:
    assert fork_request(line) == expected


def test_fork_refusal_lines() -> None:
    assert fork_refusal(DurableProductError("invalid_request"), None) == (
        "Nothing to fork yet."
    )
    assert fork_refusal(DurableProductError("invalid_request"), 9) == (
        "No visible entry 9 to fork at."
    )
    assert fork_refusal(DurableProductError("imported_history"), None) == (
        "Send a prompt first: a migrated store forks once its first prompt "
        "has seeded its history."
    )
    # A history that cannot be seeded, and every other code, take the
    # session's ordinary refusal path.
    refused = DurableProductError("imported_history", reason=IMPORTED_UNREPLAYABLE)
    assert fork_refusal(refused, None) is None
    assert fork_refusal(DurableProductError("busy"), 3) is None


class _Ui:
    def __init__(self, *lines: str) -> None:
        self.lines = [f"{line}\n" for line in lines]

    def read_line(self, _prompt: str) -> str:
        return self.lines.pop(0) if self.lines else ""


class _Session:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []

    def take_later(self) -> None:
        # DE44s: no line was typed during a run.
        return None

    def fork(self, entry_id: int | None) -> None:
        self.calls.append(("fork", entry_id))

    def select_fork(self) -> None:
        self.calls.append(("select_fork", None))

    def tree(self) -> None:
        self.calls.append(("tree", None))

    def compact(self, instructions: str | None) -> None:
        self.calls.append(("compact", instructions))

    def prompt(self, text: str, mark: int | None = None) -> None:
        self.calls.append(("prompt", text))

    def notice(self, text: str) -> None:
        self.calls.append(("notice", text))

    def hotkey(self, marker: str) -> None:
        self.calls.append(("hotkey", marker))

    def command_line(self, text: str, mark: int | None = None) -> None:
        # DE44m: other ``/`` and ``!`` lines go to the session, which runs a
        # skill or template and otherwise shows COMMANDS_UNAVAILABLE.
        self.calls.append(("command_line", text))


def test_prompts_route_fork_and_clone() -> None:
    session = _Session()
    ui = _Ui(
        "/fork", "/fork 12", "/clone", "/fork x", "/tree", "/tree 2", "hello", "/quit"
    )
    durable_tui._prompts(ui, session)  # type: ignore[arg-type]
    assert session.calls == [
        ("select_fork", None),
        ("fork", 12),
        ("fork", None),
        ("notice", FORK_USAGE),
        ("tree", None),
        ("command_line", "/tree 2"),
        ("prompt", "hello"),
    ]


# -- the session's fork --------------------------------------------------------


class _Watch:
    def __init__(self, closed=None):
        self.closed = closed

    async def drain(self):
        if self.closed is not None:
            raise self.closed

    def stop(self):
        pass


class _Feed:
    def __init__(self, closed=None):
        self.watch = _Watch(closed)
        self.unsupported = False
        self.stopped = False

    def stop(self):
        self.stopped = True


class _Product:
    _agent = None

    def __init__(self, error=None, child=5, observed=None):
        self.error, self.child, self.observed = error, child, observed
        self.calls = []
        self.waiting = ()

    async def clone(self):
        self.calls.append(("clone",))
        if self.error is not None:
            raise self.error
        return self.child

    async def fork(self, entry_id):
        self.calls.append(("fork", entry_id))
        if self.error is not None:
            raise self.error
        return self.child

    async def observe_completed(self):
        if self.observed is not None:
            raise self.observed
        raise AssertionError("not reached in these cases")

    async def queued(self):
        return self.waiting


@pytest.fixture
def worker():
    from pipy_harness.durable_sync_api import _LoopOwner

    owner = _LoopOwner(name="test-durable-tui-fork")
    try:
        yield owner
    finally:
        owner.stop()


def terminal_session(tmp_path, worker, product, feed):
    terminal = Terminal(tmp_path)
    session = object.__new__(durable_tui.DurableTerminalSession)
    session._transcript = terminal.transcript
    session._renderer = terminal.renderer
    session._sink = terminal.sink
    session._worker = worker
    session._product = product
    session._feed = feed
    session.read_only = False
    session._read_only_reason = durable_tui.VIEW_STOPPED
    session._live = ()
    session._binding = durable_tui.TerminalBinding("store", False, tmp_path, None)
    return session, terminal


@pytest.mark.parametrize(
    ("error", "entry_id", "line"),
    [
        (DurableProductError("invalid_request"), None, "Nothing to fork yet."),
        (DurableProductError("invalid_request"), 9, "No visible entry 9 to fork at."),
        (DurableProductError("imported_history"), None, "Send a prompt first:"),
    ],
)
def test_a_refused_fork_shows_one_line_and_stays_writable(
    tmp_path, worker, error, entry_id, line
):
    product, feed = _Product(error), _Feed()
    session, terminal = terminal_session(tmp_path, worker, product, feed)
    session.fork(entry_id)
    assert not session.read_only and not feed.stopped
    assert session._feed is feed
    assert len(terminal.rows()) == 1
    kind, text = terminal.rows()[0]
    assert kind == "notice" and text.startswith(line)


def test_a_fork_of_an_unseedable_store_turns_read_only(tmp_path, worker):
    error = DurableProductError("imported_history", reason=IMPORTED_UNREPLAYABLE)
    session, terminal = terminal_session(tmp_path, worker, _Product(error), _Feed())
    session.fork(None)
    assert session.read_only
    assert "cannot become a durable model context" in str(terminal.rows())


def test_a_busy_fork_shows_the_product_code(tmp_path, worker):
    error = DurableProductError("busy")
    session, terminal = terminal_session(tmp_path, worker, _Product(error), _Feed())
    session.fork(3)
    assert not session.read_only
    assert terminal.rows() == [("error", "Error: durable session refused (busy)")]


def test_a_fork_with_a_waiting_message_says_so(tmp_path, worker):
    product = _Product(DurableProductError("busy"))
    product.waiting = ((1, "followUp", "later"),)
    session, terminal = terminal_session(tmp_path, worker, product, _Feed())
    session.fork(3)
    ((kind, text),) = terminal.rows()
    assert kind == "notice" and "still waiting" in text and "Alt+Up" in text


def test_a_stopped_view_refuses_the_fork_without_committing(tmp_path, worker):
    from pipy_harness.native.durable.completed_projection import ProjectionClosed

    product = _Product()
    session, terminal = terminal_session(
        tmp_path, worker, product, _Feed(ProjectionClosed("listener_failed"))
    )
    session.fork(None)
    assert session.read_only and product.calls == []
    ((kind, text),) = terminal.rows()
    assert kind == "error" and "transcript view stopped" in text


def test_a_failed_redraw_after_the_fork_turns_read_only(tmp_path, worker):
    product = _Product(child=7, observed=RuntimeError("private"))
    feed = _Feed()
    session, terminal = terminal_session(tmp_path, worker, product, feed)
    session.fork(None)
    assert product.calls == [("clone",)] and feed.stopped
    assert session.read_only
    assert terminal.rows() == [
        ("error", durable_tui.FORK_REDRAW_FAILED.format(child=7).splitlines()[0])
    ]
    session.prompt("after")
    assert terminal.rows()[-1][0] == "notice"


@pytest.mark.parametrize("command", ["/new", "/resume"])
def test_outer_session_move_with_failed_redraw_is_read_only(
    tmp_path, worker, monkeypatch, command
):
    from types import SimpleNamespace

    from pipy_harness import ordinary_session_transition

    source = _Product(observed=RuntimeError("private"))
    session, terminal = terminal_session(tmp_path, worker, source, _Feed())
    session._workspace = tmp_path
    session._outer_sessions = True

    async def failed_attach():
        raise RuntimeError("private")

    monkeypatch.setattr(session, "_attach", failed_attach)

    async def prepared(product, operation, **kwargs):
        return product, SimpleNamespace(
            refusal=None, active=SimpleNamespace(session_id="target")
        )

    monkeypatch.setattr(ordinary_session_transition, "prepare_transition", prepared)
    session.session_command(command, "target.sqlite")
    assert session.read_only
    assert "target" in str(terminal.rows()) and "private" not in str(terminal.rows())


@pytest.mark.parametrize("command", ["/fork", "/clone", "/new", "/resume"])
def test_outer_session_moves_bind_the_lifetime_tools(
    tmp_path, worker, monkeypatch, command
):
    """Each transition hands the binding's tools to the child builder and
    the replacement's open (DE44i with DE44a2)."""
    from dataclasses import replace
    from types import SimpleNamespace

    from pipy_harness import ordinary_session_transition

    source = _Product()
    session, _terminal = terminal_session(tmp_path, worker, source, _Feed())
    session._workspace = tmp_path
    session._outer_sessions = True
    tools = {"sentinel": object()}
    session._binding = replace(session._binding, outer_sessions=True, tools=tools)
    seen = []

    async def prepared(product, operation, **kwargs):
        seen.append(kwargs["tools"])
        return product, SimpleNamespace(refusal="missing_leaf")

    monkeypatch.setattr(ordinary_session_transition, "prepare_transition", prepared)
    if command == "/fork":
        session.fork(1)
    elif command == "/clone":
        session.fork(None)
    else:
        session.session_command(command, "target.sqlite")
    assert seen == [tools]


def test_a_replacements_reports_name_their_extension(tmp_path, worker, monkeypatch):
    """The replacement's report line resolves names in the agent's registry,
    as the one the session was opened with does (DE39f)."""
    from types import SimpleNamespace

    from test_report_lines import _error, _registry

    from pipy_harness import ordinary_session_transition
    from pipy_harness.native.durable.reports import Report

    source = _Product()
    source._agent = SimpleNamespace(registry=_registry())
    session, terminal = terminal_session(tmp_path, worker, source, _Feed())
    session._workspace = tmp_path
    session._outer_sessions = True

    async def prepared(product, operation, **kwargs):
        kwargs["on_report"](Report("extension_error", _error(), extension="tools"))
        return product, SimpleNamespace(refusal="missing_leaf")

    monkeypatch.setattr(ordinary_session_transition, "prepare_transition", prepared)
    session.session_command("/new", "target.sqlite")
    assert "Durable report: extension_error extension=tools" in str(terminal.rows())


def test_a_failed_source_close_keeps_the_replacement(tmp_path, worker, monkeypatch):
    """The terminal is on the replacement once it is installed: a failed
    close of the source is one notice after the redraw (DE44a2 rebase
    reviews 1 and 2)."""
    from types import SimpleNamespace

    from pipy_harness import ordinary_session_transition

    class Failing(_Product):
        async def close(self):
            raise RuntimeError("private")

    source, replacement = Failing(), _Product()
    session, terminal = terminal_session(tmp_path, worker, source, _Feed())
    session._workspace = tmp_path
    session._outer_sessions = True

    async def prepared(product, operation, **kwargs):
        return replacement, SimpleNamespace(
            refusal=None,
            active=SimpleNamespace(session_id="target", session_path=tmp_path / "t"),
        )

    async def shown():
        # The redraw clears the transcript, as ``_show_fork`` does.
        terminal.transcript.replace_conversation(())

    monkeypatch.setattr(ordinary_session_transition, "prepare_transition", prepared)
    monkeypatch.setattr(session, "_show_fork", shown)
    session.session_command("/new", "target.sqlite")
    rows = str(terminal.rows())
    assert session._product is replacement and not session.read_only
    assert "did not close cleanly" in rows and "Opened session target" in rows
    assert "private" not in rows


# -- PTY -----------------------------------------------------------------------

# Answers "answer-for <last word of the last prompt>" and records each
# request's message roles and texts.
RECORDING = r"""
sys.path.insert(0, sys.argv[2])
import copy
from pathlib import Path
from generation_support import SPEC, JsonResponse, Wire
from pipy_harness.sdk import DurableProviderProfile
root = Path(sys.argv[1])
def _text(content):
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content)
    return content or ""
class Recording(Wire):
    def post_json(self, url, **kwargs):
        response = super().post_json(url, **kwargs)
        messages = kwargs["body"]["messages"]
        with open(root / "requests.jsonl", "a") as out:
            out.write(json.dumps([[m["role"], _text(m.get("content"))]
                for m in messages if m["role"] != "system"]) + "\n")
        users = [m for m in messages if m["role"] == "user"]
        word = _text(users[-1]["content"]).split()[-1]
        body = copy.deepcopy(dict(response.body))
        body["choices"][0]["message"]["content"] = "answer-for " + word
        return JsonResponse(200, body)
wire = Recording()
profile = DurableProviderProfile(SPEC, auth_path=root / "auth.json", env={},
    runtime_api_key="fixture-key", http_client=wire)
registry = {}
"""

PROGRAM = PRELUDE + RECORDING + LAUNCH


def requests(root):
    path = root / "requests.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def once(lines: list[str], text: str) -> int:
    found = [i for i, line in enumerate(lines) if text in line]
    assert len(found) == 1, (text, lines)
    return found[0]


@pytest.mark.skipif(sys.platform.startswith("win"), reason="POSIX PTY acceptance")
def test_clone_in_the_tui_answers_on_the_fork_and_reopens_once(tmp_path):
    import termios

    from test_tui_process import restored

    for name in ("home", "config", "state"):
        (tmp_path / name).mkdir()
    child = TuiChild(PROGRAM, tmp_path)
    try:
        assert child.event()["event"] == "launch"
        ready = child.ready_after(b"(new store)")
        child.type("prompt A\r")
        answered = child.ready_after(b"answer-for A", after=ready)
        child.type("/clone\r")
        forked = child.ready_after(b"Forked into conversation", after=answered)
        child.type("prompt B\r")
        child.ready_after(b"answer-for B", after=forked)
        child.type("\x04")
        assert child.exited() == 0
        assert restored(child.final_mode) == restored(child.initial_mode)
        lines = screen_rows(child)
    finally:
        child.close()
    assert termios is not None
    a, a_answer = once(lines, "prompt A"), once(lines, "answer-for A")
    notice = once(lines, "Forked into conversation")
    b, b_answer = once(lines, "prompt B"), once(lines, "answer-for B")
    assert a < a_answer < notice < b < b_answer
    sent = requests(tmp_path)
    assert len(sent) == 2
    assert sent[1] == [
        ["user", "prompt A"],
        ["assistant", "answer-for A"],
        ["user", "prompt B"],
    ]

    # Reopen: the fork's view once, nothing sent.
    child = TuiChild(PROGRAM, tmp_path)
    try:
        assert child.event()["event"] == "launch"
        child.ready_after(b"(reopened)")
        child.ready_after(b"answer-for B")
        child.type("\x04")
        assert child.exited() == 0
        lines = screen_rows(child)
    finally:
        child.close()
    a, a_answer = once(lines, "prompt A"), once(lines, "answer-for A")
    b, b_answer = once(lines, "prompt B"), once(lines, "answer-for B")
    assert a < a_answer < b < b_answer
    assert len(requests(tmp_path)) == 2
    assert not list(tmp_path.rglob("*.jsonl")) or all(
        p.name == "requests.jsonl" for p in tmp_path.rglob("*.jsonl")
    )
