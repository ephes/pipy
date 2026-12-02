"""DE42: the opt-in TUI's transcript is painted from committed facts only.

A product session's ``observe_completed`` watch feeds the committed event
projection, the ordinary reducer and the ordinary TUI renderer. The live
run, a reopen of the same store and a second prompt after it must each show
every committed row once, and painting must not commit anything.
"""

import asyncio
import io
import threading

from test_initial_submission_identity import contents, stores  # noqa: F401
from test_product_session import profile, tools
from tool_support import CountedWire, counts

from pipy_harness import durable_product_api as api
from pipy_harness.native.extension_chrome_state import ExtensionChromeState
from pipy_harness.native.ui.components.tool_loop_renderer import TuiToolLoopRenderer
from pipy_harness.native.ui.components.transcript import TranscriptComponent
from pipy_harness.native.ui.durable_transcript import (
    UNSUPPORTED_NOTICE,
    DurableTranscriptSink,
    attach_transcript,
)
from pipy_harness.native.ui.paint_lock import PaintLock
from pipy_harness.native.ui.screen import ScreenRenderInputs


class Terminal:
    def __init__(self, tmp_path):
        self.inputs = ScreenRenderInputs(lambda: 80, io.StringIO(), lambda: False)
        self.transcript = TranscriptComponent(
            PaintLock(threading.RLock()),
            lambda: None,
            reset_scrollback=lambda: None,
            render_inputs=self.inputs,
            replace_scrollback=lambda: None,
        )
        self.renderer = TuiToolLoopRenderer(
            transcript=self.transcript,
            chrome=ExtensionChromeState(),
            render_inputs=self.inputs,
            cwd=tmp_path,
        )
        self.sink = DurableTranscriptSink(self.renderer, self.transcript)

    def rows(self):
        """Committed history rows as (kind, first line)."""
        return [
            (kind, lines[0] if lines else "")
            for kind, lines in self.transcript.history_blocks
        ]

    def tool_rows(self):
        return [row for row in self.rows() if row[0] == "tool_box"]


async def open_product(path, wire, registry):
    return await api.open_durable_product_session(
        path, workspace=path.parent, profile=profile(path.parent, wire), tools=registry
    )


async def settled(feed, task_id):
    for _ in range(400):
        snapshot = await feed.watch.drain()
        if any(o.task_id == task_id for o in snapshot.outcomes):
            return snapshot
        await asyncio.sleep(0.01)
    raise AssertionError("run outcome never published")


def test_live_run_reopen_and_next_prompt_paint_each_row_once(tmp_path, stores):  # noqa: F811
    path = tmp_path / "session.sqlite"
    registry = tools(tmp_path)

    async def exercise():
        live = Terminal(tmp_path)
        async with await api.create_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools=registry,
        ) as product:
            feed = attach_transcript(
                await product.observe_completed(), live.sink, live.transcript
            )
            assert live.rows() == []
            admitted = await product.submit("prompt A")
            result = await product.resume()
            assert result.inspection.outcome == "completed"
            await settled(feed, admitted.generation_task_id)
            feed.stop()
        first = live.rows()
        assert [r for r in first if r[0] == "user"] == [("user", "prompt A")]
        assert len(live.tool_rows()) == 2
        assert first[-1] == ("assistant", "done")
        effects = counts(tmp_path)

        reopened = Terminal(tmp_path)
        async with await open_product(path, CountedWire(tmp_path), registry) as product:
            before = await contents(product)
            feed = attach_transcript(
                await product.observe_completed(), reopened.sink, reopened.transcript
            )
            # The baseline paints the same committed rows once, and painting
            # commits nothing.
            assert reopened.rows() == first
            assert await contents(product) == before
            assert feed.projection.apply(await feed.watch.drain()) == ()
            assert reopened.rows() == first
            admitted = await product.submit("prompt B")
            result = await product.resume()
            assert result.inspection.outcome == "completed"
            await settled(feed, admitted.generation_task_id)
            feed.stop()
        rows = reopened.rows()
        assert rows[: len(first)] == first
        added = rows[len(first) :]
        assert added[0] == ("user", "prompt B") and added[-1] == ("assistant", "done")
        assert [r for r in rows if r[0] == "user"] == [
            ("user", "prompt A"),
            ("user", "prompt B"),
        ]
        # The fixture wire answers B without tools: A's two rows stay the only
        # tool rows and no tool acted again.
        assert len(reopened.tool_rows()) == 2
        assert counts(tmp_path)["applications"] == effects["applications"]

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_a_failed_run_shows_its_error_once(tmp_path, stores):  # noqa: F811
    from test_submission_settlement import Failing

    path = tmp_path / "session.sqlite"

    async def exercise():
        terminal = Terminal(tmp_path)
        wire = Failing(fail_at=(0,))
        async with await api.create_durable_product_session(
            path, workspace=tmp_path, profile=profile(tmp_path, wire), tools={}
        ) as product:
            feed = attach_transcript(
                await product.observe_completed(), terminal.sink, terminal.transcript
            )
            admitted = await product.submit("prompt A")
            assert (await product.resume()).inspection.outcome == "failed"
            await settled(feed, admitted.generation_task_id)
            assert feed.projection.apply(await feed.watch.drain()) == ()
            feed.stop()
        rows = terminal.rows()
        assert rows[0] == ("user", "prompt A")
        errors = [r for r in rows if r[0] == "error"]
        assert len(errors) == 1 and errors[0][1].startswith("Error: ")

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_an_unsupported_shape_is_reported_once_and_paints_nothing_else(
    tmp_path,
    stores,  # noqa: F811
    monkeypatch,
):
    from pipy_harness.native.durable import event_projection

    path = tmp_path / "session.sqlite"

    async def exercise():
        terminal = Terminal(tmp_path)
        async with await api.create_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools={},
        ) as product:
            await product.submit("prompt A")

            def refuse(snapshot):
                raise ValueError("boundary-placed entries are not projected")

            monkeypatch.setattr(event_projection, "_facts", refuse)
            feed = attach_transcript(
                await product.observe_completed(), terminal.sink, terminal.transcript
            )
            feed.apply(await feed.watch.drain())
            feed.stop()
        assert terminal.rows() == [("notice", UNSUPPORTED_NOTICE.splitlines()[0])]

    asyncio.run(asyncio.wait_for(exercise(), 60))


def _edit_round(tmp_path):
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.messages import (
        AgentAssistantMessage,
        AgentToolCall,
        AgentToolResultMessage,
    )

    call = AgentToolCall(
        "call:0",
        "edit",
        ProductContent(
            '{"path": "%s", "edits": [{"oldText": "a", "newText": "b"}]}'
            % (tmp_path / "gone.txt")
        ),
    )
    assistant = AgentAssistantMessage(ProductContent(""), tool_calls=(call,))
    result = AgentToolResultMessage(
        tool_request_id="pipy-tool-call:0",
        tool_name="edit",
        content=ProductContent("stored failure"),
        provider_correlation_id="call:0",
        is_error=True,
    )
    return assistant, call, result


def test_committed_tool_calls_draw_as_stored_without_a_live_preview(
    tmp_path, monkeypatch
):
    """A committed edit is history: no preview reads today's workspace."""
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.events import (
        MessageCompleted,
        MessageStarted,
        ToolCallCompleted,
        ToolCallStarted,
    )
    from pipy_harness.native.agent.messages import AgentAssistantMessage
    from pipy_harness.native.ui.components import tool_loop_renderer

    previews = []
    monkeypatch.setattr(
        tool_loop_renderer,
        "compute_edit_preview",
        lambda *args: previews.append(args),
    )
    terminal = Terminal(tmp_path)
    assistant, call, result = _edit_round(tmp_path)
    for event in (
        MessageStarted(0, AgentAssistantMessage(ProductContent(""))),
        MessageCompleted(0, assistant),
        ToolCallStarted(0, call),
        ToolCallCompleted(0, result),
    ):
        terminal.sink.emit(event)
    assert previews == []
    ((_, lines),) = [
        b for b in terminal.transcript.history_blocks if b[0] == "tool_box"
    ]
    (state,) = [
        b.state for b in terminal.transcript.history_blocks if b[0] == "tool_box"
    ]
    assert state.preview is None and lines


def test_run_end_stops_the_working_row(tmp_path):
    from pipy_harness.native.agent.events import AgentRunCompleted, AgentRunSettled
    from pipy_harness.native.agent.results import AgentRunOutcome, AgentRunResult

    terminal = Terminal(tmp_path)
    renderer = terminal.sink._renderer
    renderer._chrome.working_visible = True
    terminal.sink.set_live(True)
    assert renderer._working_thread is not None
    done = AgentRunResult(AgentRunOutcome.SUCCEEDED, ())
    terminal.sink.emit(AgentRunCompleted(done))
    assert renderer._working_thread is None
    terminal.sink.emit(AgentRunSettled(done))
    # Still live (the resume has not returned): the end does not restart it.
    assert renderer._working_thread is None
    assert terminal.transcript.working_text == ""


def test_a_committed_skill_prompt_folds_like_a_restored_one(tmp_path):
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.events import MessageCompleted
    from pipy_harness.native.agent.messages import AgentUserMessage

    terminal = Terminal(tmp_path)
    text = '<skill name="demo" location="/s/demo.md">\nbody\n</skill>\n\nargs here'
    terminal.sink.emit(MessageCompleted(0, AgentUserMessage(ProductContent(text))))
    kinds = [kind for kind, _ in terminal.transcript.history_blocks]
    assert kinds[-1] == "user" and terminal.rows()[-1] == ("user", "args here")
    assert len(kinds) == 2 and "body" not in str(terminal.rows()[-1])


def test_a_paint_failure_is_not_reported_as_an_unsupported_shape(
    tmp_path,
    stores,  # noqa: F811
    monkeypatch,
):
    import pytest

    path = tmp_path / "session.sqlite"

    async def exercise():
        terminal = Terminal(tmp_path)
        async with await api.create_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools={},
        ) as product:
            await product.submit("prompt A")

            def broken(self, text):
                raise ValueError("paint failed")

            monkeypatch.setattr(TuiToolLoopRenderer, "render_user_message", broken)
            watch = await product.observe_completed()
            with pytest.raises(ValueError, match="paint failed"):
                attach_transcript(watch, terminal.sink, terminal.transcript)
            # attach released the watch it could not hand back.
            await asyncio.wait_for(watch.wait_closed(), 5)
        assert UNSUPPORTED_NOTICE not in str(terminal.rows())

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_stopping_the_feed_clears_its_working_row(tmp_path, stores):  # noqa: F811
    path = tmp_path / "session.sqlite"

    async def exercise():
        terminal = Terminal(tmp_path)
        renderer = terminal.sink._renderer
        renderer._chrome.working_visible = True
        async with await api.create_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools={},
        ) as product:
            feed = attach_transcript(
                await product.observe_completed(), terminal.sink, terminal.transcript
            )
            terminal.sink.set_live(True)
            assert renderer._working_thread is not None
            feed.stop()
            assert renderer._working_thread is None
            assert terminal.transcript.working_text == ""

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_a_stored_assistant_start_shows_no_working_row_when_idle(tmp_path):
    from pipy_harness.native.agent.content import ProductContent
    from pipy_harness.native.agent.events import MessageCompleted, MessageStarted
    from pipy_harness.native.agent.messages import AgentAssistantMessage

    terminal = Terminal(tmp_path)
    renderer = terminal.sink._renderer
    renderer._chrome.working_visible = True
    started = []
    original = type(renderer).show_working
    renderer.show_working = lambda: (started.append(1), original(renderer))
    answer = AgentAssistantMessage(ProductContent("stored answer"))
    terminal.sink.emit(MessageStarted(0, AgentAssistantMessage(ProductContent(""))))
    terminal.sink.emit(MessageCompleted(0, answer))
    assert started == [] and renderer._working_thread is None
    assert terminal.rows()[-1] == ("assistant", "stored answer")


def test_an_unsupported_live_snapshot_clears_the_working_row(
    tmp_path,
    stores,  # noqa: F811
    monkeypatch,
):
    from pipy_harness.native.durable import event_projection

    path = tmp_path / "session.sqlite"

    async def exercise():
        terminal = Terminal(tmp_path)
        renderer = terminal.sink._renderer
        renderer._chrome.working_visible = True
        async with await api.create_durable_product_session(
            path,
            workspace=tmp_path,
            profile=profile(tmp_path, CountedWire(tmp_path)),
            tools={},
        ) as product:
            await product.submit("prompt A")
            feed = attach_transcript(
                await product.observe_completed(), terminal.sink, terminal.transcript
            )
            terminal.sink.set_live(True)
            assert renderer._working_thread is not None

            def refuse(snapshot):
                raise ValueError("boundary-placed entries are not projected")

            monkeypatch.setattr(event_projection, "_facts", refuse)
            feed.apply(await feed.watch.drain())
            assert renderer._working_thread is None
            assert terminal.rows()[-1][0] == "notice"
            feed.stop()

    asyncio.run(asyncio.wait_for(exercise(), 60))
