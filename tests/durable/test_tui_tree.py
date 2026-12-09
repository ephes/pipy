"""DE42u2: the bound path, its fork children and the prompt fork selector."""

from __future__ import annotations

import asyncio
import sys

import pytest
import test_legacy_seed as legacy
from generation_support import Wire
from test_initial_submission_identity import contents, create, stores  # noqa: F401
from test_tui_forks import PROGRAM, once, record_bash, requests
from test_tui_process import READY, TuiChild, restored, screen_rows

from pipy_harness import durable_tui_tree
from pipy_harness.native.durable.conversation_tree import (
    ActiveRange,
    Branch,
    ChildCursor,
    Children,
    ConversationTree,
    ForkPoint,
)
from pipy_harness.sdk import open_durable_product_session


def test_prompt_choices_follow_the_bound_history_and_its_entry_cuts(tmp_path, stores):  # noqa: F811
    async def choices(product):
        watch = await product.observe_completed()
        try:
            return [
                (p.text, p.before)
                for p in durable_tui_tree.fork_choices(watch.snapshot)
            ]
        finally:
            watch.stop()

    async def exercise():
        async with await create(tmp_path / "store", Wire()) as product:
            assert await choices(product) == []
            first = await product.submit("first")
            await product.resume()
            display = await record_bash(product, "echo first")
            await product.submit("repeat\nme")
            await product.resume()
            await product.clone()
            await product.fork(display)
            # The first own prompt inherits the fork point as its predecessor.
            await product.submit("repeat\nme")
            await product.resume()
            assert await choices(product) == [("repeat\nme", display), ("first", None)]
            await product.fork(first.entry_id)
            assert await choices(product) == [("first", None)]

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_a_first_prompt_after_an_import_keeps_the_seed(tmp_path, monkeypatch):
    monkeypatch.setenv("PIPY_NATIVE_WRITER_LOCK_DIR", str(tmp_path / "locks"))
    source, workspace = legacy.rich_tree(tmp_path)
    path = legacy.migrate(tmp_path, source, workspace)

    async def exercise():
        async with await open_durable_product_session(
            path,
            workspace=workspace,
            profile=legacy.profile(tmp_path, Wire()),
            tools={},
        ) as product:
            await product.submit("new prompt")
            watch = await product.observe_completed()
            (choice,) = durable_tui_tree.fork_choices(watch.snapshot)
            watch.stop()
            entries, _ = await contents(product)
            (seed,) = [
                e.id
                for e in entries.values()
                if e.to_tree()["kind"] == legacy.SEED_KIND
            ]
            assert choice.text == "new prompt" and choice.before == seed

    asyncio.run(asyncio.wait_for(exercise(), 60))


def test_tree_lists_path_and_all_pages_of_direct_children():
    root = Branch(1, None, None, ActiveRange(None, None, 12))
    bound = Branch(2, ForkPoint(1, 7), None, ActiveRange(None, None, 10))
    child = Branch(3, ForkPoint(2, 8), None, ActiveRange(4, 6, 8))
    later = Branch(4, ForkPoint(2, 9), None, ActiveRange(None, None, 9))
    next_page = ChildCursor(2, 3, "ascending")

    class Product:
        async def tree(self):
            return ConversationTree((root, bound), Children((child,), next_page))

        async def children(self, *, cursor):
            assert cursor == next_page
            return Children((later,), None)

    assert asyncio.run(durable_tui_tree.tree_lines(Product())) == [
        "Root conversation 1 (active: first..12).",
        "Current conversation 2 from 1 at entry 7 (active: first..10).",
        "Child conversation 3 from 2 at entry 8 (active: 4..8, marker 6).",
        "Child conversation 4 from 2 at entry 9 (active: first..9).",
    ]


@pytest.mark.skipif(sys.platform.startswith("win"), reason="POSIX PTY acceptance")
def test_tree_and_fork_selector_edit_on_the_chosen_prefix(tmp_path):
    for name in ("home", "config", "state"):
        (tmp_path / name).mkdir()
    child = TuiChild(PROGRAM, tmp_path)
    try:
        assert child.event()["event"] == "launch"
        ready = child.ready_after(b"(new store)")
        child.type("/tree\r")
        ready = child.ready_after(b"No fork children.", after=ready)
        child.type("/fork\r")
        ready = child.ready_after(b"No committed prompts to fork.", after=ready)
        child.type("prompt A\r")
        ready = child.ready_after(b"answer-for A", after=ready)
        child.type("/fork\r")
        chosen = child.ready_after(b"Fork before prompt", after=ready)
        child.type("\r")
        ready = child.ready_after(b"No entry before this prompt", after=chosen)
        child.type("prompt B\r")
        ready = child.ready_after(b"answer-for B", after=ready)
        child.type("prompt C\r")
        ready = child.ready_after(b"answer-for C", after=ready)
        child.type("/fork\r")
        chosen = child.ready_after(b"Fork before prompt", after=ready)
        child.type("\x1b")
        ready = child.wait_for(READY, after=chosen)
        child.type("/fork\r")
        chosen = child.ready_after(b"Fork before prompt", after=ready)
        child.type("\x1b[B\r")
        ready = child.ready_after(b"Forked into conversation", after=chosen)
        assert len(requests(tmp_path)) == 3
        child.type(" edited\r")
        ready = child.ready_after(b"answer-for edited", after=ready)
        child.type("/tree\r")
        child.ready_after(b"No fork children.", after=ready)
        child.type("\x04")
        assert child.exited() == 0
        assert restored(child.final_mode) == restored(child.initial_mode)
        lines = screen_rows(child)
        assert once(lines, "Root conversation") < once(lines, "Current conversation")
        assert not any("answer-for B" in line for line in lines)
    finally:
        child.close()
    assert requests(tmp_path)[3:] == [
        [
            ["user", "prompt A"],
            ["assistant", "answer-for A"],
            ["user", "prompt B edited"],
        ]
    ]
