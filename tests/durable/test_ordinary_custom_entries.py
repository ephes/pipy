"""DE44zi: a command's ``ctx.append_entry`` on the ordinary durable routes.

The ordinary session appends a ``custom`` entry to its tree (Pi
``appendEntry``): never sent to the model, drawn in the terminal with the
extension's entry renderer, listed by RPC ``get_tree``/``get_entries`` as
Pi's ``custom`` entry and left out of ``get_messages``. The durable route
holds the entry until the conversation is idle and commits it as a
display-only ``pipy.custom-entry`` record before the inputs the command
queued: every request leaves it out, as the ordinary requests do (compared
request by request), the completed view lists it as a display, the editor
draws it with the entry renderer, and RPC lists it as Pi's entry. Data a
store cannot keep exactly refuses by name before any write. SQLite
evidence also comes from a fresh process SIGKILLed after the entry's
commit and before the command's prompt was admitted.

The workspace is ``test_ordinary_extension_inputs``'s (its ``queue``
extension) with the ``entries`` extension.
"""

from __future__ import annotations

import signal
from types import SimpleNamespace

import pytest
from sqlite_child_support import Child
from test_ordinary_extension_catalog import (
    ENV,
    SUPPORT,
    run,
    session_files,
    stores,
    use_wire,
)
from test_ordinary_extension_inputs import PRINT_PROGRAM, root  # noqa: F401
from test_ordinary_extension_messages import _lines, _no_editor, bodies, turns
from test_ordinary_input_parity import _durable, _ordinary

from pipy_harness import sdk

ENTRIES = r"""
class Mark:
    def __init__(self, text):
        self.text = text
    def render(self, width):
        return [self.text]
def activate(api):
    def mark(ctx, args):
        ctx.append_entry("mark", {"n": args})
        api.send_user_message("after " + args)
    def plain(ctx, args):
        ctx.append_entry("plain")
    def bad(ctx, args):
        # A lone surrogate: no UTF-8 writer encodes it (``float("nan")``
        # would not do: the ordinary JSON-safe copy makes it a string).
        ctx.append_entry("mark", {"x": "\ud800"})
    def look(ctx, args):
        session = ctx.session_manager
        last = ctx.conversation.last_assistant_message()
        ctx.ui.notify("look " + repr((
            [e.type for e in session.get_branch()],
            [dict(e.data["data"]) for e in session.get_entries() if e.type == "custom"],
            None if last is None else (last.text, last.complete),
            bool(session.get_session_id()),
            session.get_session_file(),
        )))
    api.register_command("look", "Show the session", look)
    api.register_command("mark", "Append an entry and prompt", mark)
    api.register_command("plain", "Append an entry without data", plain)
    api.register_command("bad", "Append data no store keeps", bad)
    api.register_entry_renderer(
        "mark", lambda entry, context: Mark("[mark] " + str(entry["data"]["n"]))
    )
"""

REFUSED = "custom entry data a durable store cannot keep exactly"


@pytest.fixture
def entries(root):  # noqa: F811
    (root / "PIPY_CONFIG_HOME" / "extensions" / "entries.py").write_text(
        ENTRIES, encoding="utf-8"
    )
    return root


def _displays(store, workspace):
    with sdk.open_durable_sync_session(store, workspace=workspace) as session:
        completed = session.completed()
    return [
        (d.kind, None if d.data is None else d.data.thaw(), d.after)
        for d in completed.displays
    ]


MARKED = ("pipy.custom-entry", {"customType": "mark", "data": {"n": "1"}}, 0)


def test_both_routes_send_the_same_requests_around_an_entry(entries, monkeypatch):
    prompts = ("/mark 1", "/plain", "more")
    ordinary = _ordinary(entries, monkeypatch, prompts)
    durable = _durable(entries, prompts)
    assert len(ordinary) == 2
    assert durable == ordinary


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_print_stores_the_entry_before_the_commands_run(entries, monkeypatch, flags):
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(entries, monkeypatch, calls=())
    code, streams = run(monkeypatch, entries, "-p", "--no-mcp", *flags, "/mark 1")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    assert [turns(body) for body in bodies(wire)] == [[("user", "after 1")]]
    # The ordinary headless session shows no entry.
    assert "mark" not in streams.stderr
    if flags:
        assert session_files(entries) == []
        return
    (store,) = stores(entries)
    assert _displays(store, entries / "work") == [MARKED]
    code, streams = run(
        monkeypatch, entries, "--mode", "json", "--no-mcp", "-c", "more"
    )
    assert code == 0, streams.stderr
    assert turns(bodies(wire)[1]) == [
        ("user", "after 1"),
        ("assistant", "done"),
        ("user", "more"),
    ]
    for _ in range(2):
        assert _displays(store, entries / "work") == [MARKED]


def test_an_entry_without_data_keeps_none(entries, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    use_wire(entries, monkeypatch, calls=())
    code, streams = run(monkeypatch, entries, "-p", "--no-mcp", "/plain")
    assert code == 0, streams.stderr
    (store,) = stores(entries)
    assert _displays(store, entries / "work") == [
        ("pipy.custom-entry", {"customType": "plain"}, 0)
    ]


def test_data_a_store_cannot_keep_refuses_by_name(entries, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(entries, monkeypatch, calls=())
    code, streams = run(monkeypatch, entries, "-p", "--no-mcp", "/bad")
    # The command fails as any failing extension command does.
    assert code == 0, streams.stderr
    assert REFUSED in streams.stderr
    assert wire.calls == []
    for store in stores(entries):
        assert _displays(store, entries / "work") == []


def test_the_sdk_lists_the_entry_as_a_display(entries, monkeypatch):
    from test_ordinary_extension_catalog import profile
    from tool_support import CountedWire

    monkeypatch.setenv(ENV, "1")
    wire = CountedWire(entries, ())
    with sdk.create_product_session(
        workspace=entries / "work", provider=profile(entries, wire)
    ) as session:
        session.submit("/mark 1")
        completed = session._sync.completed()
    assert [(d.kind, d.data.thaw(), d.after) for d in completed.displays] == [MARKED]


def test_the_line_mode_runs_the_command(entries, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    _no_editor(monkeypatch)
    wire = use_wire(entries, monkeypatch, calls=())
    code, shown = _lines(monkeypatch, entries, "/mark 2\n")
    assert code == 0, shown
    assert [turns(body) for body in bodies(wire)] == [[("user", "after 2")]]
    (store,) = stores(entries)
    assert _displays(store, entries / "work") == [
        ("pipy.custom-entry", {"customType": "mark", "data": {"n": "2"}}, 0)
    ]


@pytest.mark.parametrize("switched", [False, True], ids=["opened", "switched"])
def test_the_editor_draws_a_stored_entry_with_its_renderer(
    entries, monkeypatch, switched
):
    """The editor draws the committed entry where it stands, with the
    extension's entry renderer, as the ordinary terminal draws its tree's
    ``custom`` entry (restored history; nothing runs again),
    also after a session change drew the conversation anew."""
    from test_tui_transcript import Terminal

    from pipy_harness import durable_tui, tui_durable
    from pipy_harness.durable_sync_api import _LoopOwner
    from pipy_harness.native.extension_chrome_state import ExtensionChromeState

    monkeypatch.setenv(ENV, "1")
    _no_editor(monkeypatch)
    wire = use_wire(entries, monkeypatch, calls=())
    code, shown = _lines(monkeypatch, entries, "/mark 3\n")
    assert code == 0, shown
    painted: list[str] = []

    def editor(binding, **_kwargs):
        terminal = Terminal(entries)
        components = SimpleNamespace(
            transcript=terminal.transcript,
            chrome=SimpleNamespace(record=ExtensionChromeState()),
            screen=SimpleNamespace(render_inputs=terminal.inputs),
            pending_messages=SimpleNamespace(show=lambda _queued: None),
        )
        worker = _LoopOwner(name="test-durable-entries")
        try:
            session = durable_tui.DurableTerminalSession(
                binding,
                SimpleNamespace(components=components, keybindings_manager=None),
                worker,
            )
            worker.schedule(session._connect).result()
            if switched:
                worker.schedule(session._show_fork).result()
            worker.schedule(session._disconnect).result()
        finally:
            worker.stop()
        painted.extend(
            str(line)
            for _kind, lines in terminal.transcript.history_blocks
            for line in lines
        )
        return 0

    monkeypatch.setattr(durable_tui, "run_terminal", editor)
    monkeypatch.setattr(tui_durable, "_terminal", lambda: True)
    code, streams = run(monkeypatch, entries, "-c", "--no-mcp")
    assert code == 0, streams.stderr
    text = "\n".join(painted)
    assert text.count("[mark] 3") == 1, text
    assert text.index("[mark] 3") < text.index("after 3")
    assert len(wire.calls) == 1


# -- a command reads the session ------------------------------------------------------


def _seen(store):
    """What ``/look`` shows after ``/mark 1`` and its answer."""
    types = ["custom", "message", "message"]
    file = None if store is None else str(store)
    return "look " + repr((types, [{"n": "1"}], ("done", True), True, file))


def test_a_print_command_reads_the_stored_session(entries, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    use_wire(entries, monkeypatch, calls=())
    empty = "look " + repr(([], [], None, True))[:-1]
    code, streams = run(monkeypatch, entries, "-p", "--no-session", "/look")
    assert code == 0 and empty in streams.stderr, streams.stderr
    assert run(monkeypatch, entries, "-p", "--no-mcp", "/mark 1")[0] == 0
    (store,) = stores(entries)
    code, streams = run(monkeypatch, entries, "-p", "--no-mcp", "-c", "/look")
    assert code == 0 and _seen(store) in streams.stderr, streams.stderr


def test_an_sdk_command_reads_the_session(entries, monkeypatch, capsys):
    from test_ordinary_extension_catalog import profile
    from tool_support import CountedWire

    monkeypatch.setenv(ENV, "1")
    shown: list[str] = []
    with sdk.create_product_session(
        workspace=entries / "work",
        provider=profile(entries, CountedWire(entries, ())),
        diagnostic_sink=shown.append,
    ) as session:
        session.submit("/mark 1")
        session.submit("/look")
    assert _seen(None) in "".join(shown) + capsys.readouterr().err


def test_a_terminal_command_reads_the_session(entries, monkeypatch):
    monkeypatch.setenv(ENV, "1")
    _no_editor(monkeypatch)
    use_wire(entries, monkeypatch, calls=())
    code, shown = _lines(monkeypatch, entries, "/mark 1\n/look\n")
    assert code == 0, shown
    (store,) = stores(entries)
    assert _seen(store) in shown


def test_an_rpc_command_reads_the_session(entries, monkeypatch):
    from test_ordinary_extension_events import _rpc
    from test_ordinary_rpc import ask, ends

    rpc, _wire = _rpc(entries, monkeypatch)
    try:
        assert ask(rpc, {"id": "c", "type": "prompt", "message": "/mark 1"})["success"]
        rpc.until(ends(1))
        assert ask(rpc, {"id": "l", "type": "prompt", "message": "/look"})["success"]
        store = ask(rpc, {"id": "s", "type": "get_state"})["data"]["sessionFile"]
    finally:
        assert rpc.close() == 0
    assert _seen(store) in rpc.errors.read_text(encoding="utf-8")


def test_rpc_lists_the_entry_as_pis_custom_entry(entries, monkeypatch):
    from test_ordinary_extension_events import _rpc
    from test_ordinary_rpc import ask, ends, roles_and_texts

    rpc, wire = _rpc(entries, monkeypatch)
    try:
        handled = ask(rpc, {"id": "c", "type": "prompt", "message": "/mark 4"})
        assert handled["success"], handled
        rpc.until(ends(1))
        listed = ask(rpc, {"id": "m", "type": "get_messages"})["data"]["messages"]
        tree = ask(rpc, {"id": "t", "type": "get_entries"})["data"]["entries"]
    finally:
        assert rpc.close() == 0
    assert [entry["type"] for entry in tree] == ["custom", "message", "message"]
    assert {key: tree[0][key] for key in ("customType", "data")} == {
        "customType": "mark",
        "data": {"n": "4"},
    }
    assert roles_and_texts(listed) == [("user", "after 4"), ("assistant", "done")]
    assert turns(bodies(wire)[0]) == [("user", "after 4")]


# -- SIGKILL after the entry's commit ------------------------------------------------


ENTRY_PROGRAM = (
    PRINT_PROGRAM.replace(
        "rows=[sqlite._decode(r[0]) for r in db.execute('SELECT record FROM tasks')]",
        "rows=[sqlite._decode(r[0]) for r in db.execute('SELECT record FROM entries')]",
    )
    .replace(
        "if any(r['kind']=='pi.generation' for r in rows): barrier(cut)",
        "if any(r['kind']=='pipy.custom-entry' for r in rows): barrier(cut)",
    )
    .replace("'/queue x'", "'/mark 5'")
)


def test_a_kill_after_the_entry_commit_keeps_it_once(entries, monkeypatch):
    """The committed entry stays once in every reopen and is never sent;
    the command's prompt was still in the process's memory and ends with
    it."""
    assert ENTRY_PROGRAM.count("pipy.custom-entry") == 1
    assert ENTRY_PROGRAM.count("'/mark 5'") == 1
    with Child(
        ENTRY_PROGRAM, str(entries), SUPPORT, "committed", home=entries
    ) as child:
        before = child.expect("committed")
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    assert before["counts"]["providers"] == 0
    (store,) = stores(entries)
    marked = ("pipy.custom-entry", {"customType": "mark", "data": {"n": "5"}}, 0)
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(entries, monkeypatch, calls=())
    code, streams = run(monkeypatch, entries, "--mode", "json", "--no-mcp", "-c", "go")
    assert code == 0, streams.stderr
    assert [turns(body) for body in bodies(wire)] == [[("user", "go")]]
    for _ in range(2):
        assert _displays(store, entries / "work") == [marked]
    assert stores(entries) == [store]


# -- the route's held entries --------------------------------------------------------


def test_an_entry_taken_while_a_run_is_admitted_waits_for_its_end(entries, monkeypatch):
    """Held while a run is admitted (an RPC command beside a run), the
    entry commits once the conversation is idle, before the held inputs."""
    from test_ordinary_extension_catalog import profile
    from tool_support import CountedWire

    from pipy_harness.native.durable.custom_messages import CustomEntryRecord

    monkeypatch.setenv(ENV, "1")
    wire = CountedWire(entries, ())
    with sdk.create_product_session(
        workspace=entries / "work", provider=profile(entries, wire)
    ) as session:
        sync = session._sync
        product = sync._product
        busy = sync._call(lambda: product.submit("busy", when_busy="reject"))
        held = product._next_turn
        held.hold_entry(CustomEntryRecord("mark", {"n": "6"}))
        assert sync._call(product.admit_held_inputs) == ()
        assert len(held.entries()) == 1
        session._settled(busy.submission_id)
        session.run_queued()
        completed = sync.completed()
    assert held.entries() == ()
    assert [(d.kind, d.data.thaw(), d.after) for d in completed.displays] == [
        ("pipy.custom-entry", {"customType": "mark", "data": {"n": "6"}}, 2)
    ]


def test_a_migrated_store_before_its_first_prompt_drops_the_entry_by_name(
    entries, monkeypatch
):
    """The imported history is placed by the first admission, so an entry
    before it would come first: dropped by name, nothing written."""
    from test_ordinary_extension_catalog import profile
    from tool_support import CountedWire

    from pipy_harness import durable_product_api
    from pipy_harness.native.durable.custom_messages import CustomEntryRecord

    monkeypatch.setenv(ENV, "1")
    monkeypatch.setattr(durable_product_api, "_unseeded", lambda _value: True)
    wire = CountedWire(entries, ())
    notices: list[str] = []
    with sdk.create_product_session(
        workspace=entries / "work", provider=profile(entries, wire)
    ) as session:
        sync = session._sync
        product = sync._product
        held = product._next_turn
        monkeypatch.setattr(held, "_notify", notices.append)
        held.hold_entry(CustomEntryRecord("mark", {"n": "7"}))
        assert sync._call(product.admit_held_inputs) == ()
        completed = sync.completed()
    assert held.entries() == () and completed.displays == ()
    assert notices == [
        "extension command: 1 custom entry dropped (a migrated session places "
        "its imported history with its first prompt)"
    ]


def test_an_entry_held_during_an_entry_commit_goes_before_the_inputs(
    entries, monkeypatch
):
    """An RPC command running while the route commits a held entry appends
    an entry and queues a prompt: its entry commits before its prompt, as
    the ordinary tree appends it when the command runs."""
    from test_ordinary_extension_catalog import profile
    from tool_support import CountedWire

    from pipy_harness.native.durable.custom_messages import CustomEntryRecord
    from pipy_harness.native.extension_types import QueuedUserMessage
    from pipy_harness.ordinary_messages import route_queued

    monkeypatch.setenv(ENV, "1")
    wire = CountedWire(entries, ())
    with sdk.create_product_session(
        workspace=entries / "work", provider=profile(entries, wire)
    ) as session:
        sync = session._sync
        product = sync._product
        held = product._next_turn
        append = product._append

        async def beside(entry):
            appended = await append(entry)
            if entry.data == {"n": "1"}:
                held.hold_entry(CustomEntryRecord("mark", {"n": "2"}))
                held._runtime.outbox.append(QueuedUserMessage("late", {}))
                route_queued(held._runtime, print, "command", held)
            return appended

        monkeypatch.setattr(product, "_append", beside)
        held.hold_entry(CustomEntryRecord("mark", {"n": "1"}))
        (admission,) = sync._call(product.admit_held_inputs)
        assert held.entries() == ()
        session._settled(admission.submission_id)
        completed = sync.completed()
    assert [(d.data.thaw()["data"], d.after) for d in completed.displays] == [
        ({"n": "1"}, 0),
        ({"n": "2"}, 0),
    ]
    assert [m.decode().content.value for m in completed.messages][0] == "late"


def test_an_entry_held_while_an_input_is_prepared_keeps_that_input_first(
    entries, monkeypatch
):
    """An entry appended while a taken follow-up meets its hooks commits
    first; the follow-up stays taken, so the steer its ``input`` hook
    queued does not overtake it (review round 2)."""
    from test_ordinary_extension_catalog import profile
    from test_ordinary_extension_inputs import _custom
    from tool_support import CountedWire

    from pipy_harness.native.durable.custom_messages import CustomEntryRecord

    monkeypatch.setenv(ENV, "1")
    wire = CountedWire(entries, ())
    with sdk.create_product_session(
        workspace=entries / "work", provider=profile(entries, wire)
    ) as session:
        sync = session._sync
        product = sync._product
        held = product._next_turn
        held._runtime.custom_outbox.append(_custom("steer f", deliverAs="followUp"))
        prepared = held.prepared
        once: list[int] = []

        def beside(item):
            ready = prepared(item)
            if not once:
                once.append(1)
                held.hold_entry(CustomEntryRecord("mark", {"n": "3"}))
            return ready

        monkeypatch.setattr(held, "prepared", beside)
        (admission,) = sync._call(product.admit_held_inputs)
        session._settled(admission.submission_id)
        completed = sync.completed()
    assert [m.decode().content.value for m in completed.messages][0] == "steer f"
    assert [(d.data.thaw()["data"], d.after) for d in completed.displays] == [
        ({"n": "3"}, 0)
    ]
