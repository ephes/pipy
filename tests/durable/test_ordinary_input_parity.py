"""DE44zi: extension steers, follow-ups and prompts send the ordinary requests.

The ordinary loop takes every input an extension queued as an accepted input
of its own once the active run ended (``CodingInputQueue.take_next``,
``CodingAcceptedInputPreparer``): its ``input`` hooks and ``@path``
references (the history keeps the text sent, the run's requests carry the
hooks' text), its run's ``before_agent_start`` hooks and the next-turn
context waiting; the agent loop's end retains the next steer or follow-up
(``take_next_for_agent_loop``) before the next drain takes what the run's
hooks sent. The durable route admits each held input the same way, so both
routes send the same requests, compared here request by request (messages
and system prompt) on the SDK, and as the wire bodies on print over Memory,
SQLite and a reopened store. SQLite evidence also comes from a fresh process
SIGKILLed after the second run's admission committed and before its request.

The workspace is ``test_ordinary_extension_inputs``'s (its ``queue``
extension) with the extensions each test adds.
"""

from __future__ import annotations

import signal

import pytest
from sqlite_child_support import Child
from test_ordinary_agent_start import system
from test_ordinary_extension_catalog import (
    ENV,
    SUPPORT,
    profile,
    run,
    session_files,
    stores,
    use_wire,
)
from test_ordinary_extension_inputs import FOLLOWS, PRINT_PROGRAM, root  # noqa: F401
from test_ordinary_extension_messages import bodies, turns
from test_ordinary_sdk import Recording, record_requests
from tool_support import CountedWire

from pipy_harness import sdk

INPUTS = r"""
def activate(api):
    def hooked_inputs(ctx, args):
        api.send_message(
            {"customType": "note", "content": "rewrite a", "display": False},
            {"deliverAs": "steer"},
        )
        api.send_message(
            {"customType": "note", "content": "steer b", "display": False},
            {"deliverAs": "followUp"},
        )
    def hooked_trigger(ctx, args):
        api.send_message(
            {"customType": "note", "content": "rewrite c", "display": False},
            {"triggerTurn": True},
        )
    def referenced(ctx, args):
        api.send_message(
            {"customType": "note", "content": "see @notes.txt", "display": False},
            {"deliverAs": "steer"},
        )
        api.send_user_message("read @notes.txt")
    api.register_command("hk", "Inputs the input hooks change", hooked_inputs)
    api.register_command("tr", "A triggerTurn message the hooks change", hooked_trigger)
    api.register_command("ref", "Inputs with references", referenced)
"""

# What the ordinary loop sends for ``hello`` with ``FOLLOWS`` (its
# ``before_agent_start`` hook queues a follow-up and a steer on its first two
# runs): every input a run of its own, the hook run for each, the follow-up
# the first run's end retained ahead of the second run's steer.
FIVE = [
    [("user", "hello")],
    [("user", "hello"), ("assistant", "done"), ("user", "S 1")],
    [
        ("user", "hello"),
        ("assistant", "done"),
        ("user", "S 1"),
        ("assistant", "done"),
        ("user", "Again 1"),
    ],
    [
        ("user", "hello"),
        ("assistant", "done"),
        ("user", "S 1"),
        ("assistant", "done"),
        ("user", "Again 1"),
        ("assistant", "done"),
        ("user", "S 2"),
    ],
    [
        ("user", "hello"),
        ("assistant", "done"),
        ("user", "S 1"),
        ("assistant", "done"),
        ("user", "Again 1"),
        ("assistant", "done"),
        ("user", "S 2"),
        ("assistant", "done"),
        ("user", "Again 2"),
    ],
]


@pytest.fixture
def parity(root, monkeypatch):  # noqa: F811
    for name, source in (("follows", FOLLOWS), ("inputs", INPUTS)):
        (root / "PIPY_CONFIG_HOME" / "extensions" / f"{name}.py").write_text(
            source, encoding="utf-8"
        )
    (root / "work" / "notes.txt").write_text("the notes\n", encoding="utf-8")
    return root


def _shape(request) -> tuple[list[tuple[str, str, int]], str]:
    """A provider request as both routes build it: each message's type,
    text and image count, and the system prompt."""
    messages = []
    for message in request.messages:
        content = getattr(message, "content", None)
        messages.append(
            (
                type(message).__name__,
                getattr(content, "value", str(content)),
                len(getattr(message, "images", ()) or ()),
            )
        )
    return messages, request.system_prompt


def _ordinary(base, monkeypatch, prompts, provider=None):
    """The ordinary SDK (the legacy policy) answers ``prompts``."""
    monkeypatch.setenv(ENV, "0")
    provider = provider or Recording()
    with sdk.create_product_session(
        workspace=base / "work", provider=provider
    ) as session:
        for prompt in prompts:
            session.submit(prompt)
    return [_shape(request) for request in provider.requests]


def _durable(base, prompts, wire=None):
    """The ordinary SDK under the durable policy answers ``prompts``."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(ENV, "1")
        seen = record_requests(patch)
        with sdk.create_product_session(
            workspace=base / "work",
            provider=profile(base, wire or CountedWire(base, ())),
        ) as session:
            for prompt in prompts:
                session.submit(prompt)
    return [_shape(request) for request in seen]


@pytest.mark.parametrize(
    "prompts",
    [
        ("hello",),
        ("/queue x",),
        ("/many x",),
        ("/two x",),
        ("steer me",),
        ("/hooked y", "more"),
        ("/hk",),
        ("/tr",),
        ("/ref",),
    ],
    ids=[
        "agent-start-hook-queues",
        "steer-follow-up-prompt",
        "three-steers",
        "two-prompts",
        "input-hook-steer",
        "hooked-prompt-history",
        "hooked-custom-inputs",
        "hooked-trigger",
        "references",
    ],
)
def test_both_routes_send_the_same_requests(parity, monkeypatch, prompts):
    ordinary = _ordinary(parity, monkeypatch, prompts)
    durable = _durable(parity, prompts)
    assert len(durable) == len(ordinary)
    for number, (sent, expected) in enumerate(zip(durable, ordinary, strict=True)):
        assert sent == expected, f"request {number}"


ONCE = r"""
SENT = []
def activate(api):
    def on_start(event, ctx):
        if not SENT:
            SENT.append(1)
            api.send_message(
                {"customType": "note", "content": "Again", "display": False},
                {"deliverAs": "followUp"},
            )
    api.on("before_agent_start", on_start)
"""


def test_a_follow_up_queued_for_a_failed_run_runs_after_it(parity, monkeypatch):
    """The ordinary loop runs a follow-up the failed run's hook queued once
    that run ended (its extension lanes outlive a failure); DE44zg kept it
    under ``afterFailedRun`` instead."""
    from datetime import UTC, datetime

    from generation_support import JsonResponse

    from pipy_harness.models import HarnessStatus
    from pipy_harness.native.models import ProviderResult

    extensions = parity / "PIPY_CONFIG_HOME" / "extensions"
    (extensions / "follows.py").unlink()
    (extensions / "once.py").write_text(ONCE, encoding="utf-8")

    class Failing(Recording):
        def complete(self, request, **kwargs):
            if self.requests:
                return super().complete(request, **kwargs)
            self.requests.append(request)
            now = datetime.now(UTC)
            return ProviderResult(
                status=HarnessStatus.FAILED,
                provider_name=self.name,
                model_id=self.model_id,
                started_at=now,
                ended_at=now,
                error_type="ProviderError",
                error_message="Invalid request",
            )

    class Refused(CountedWire):
        def post_json(self, url, **kwargs):
            answer = super().post_json(url, **kwargs)
            if len(self.calls) > 1:
                return answer
            return JsonResponse(400, {"error": {"message": "Invalid request"}})

    ordinary = _ordinary(parity, monkeypatch, ("hello",), Failing())
    durable = _durable(parity, ("hello",), Refused(parity, ()))
    assert [[text for _, text, _ in shape[0]] for shape in ordinary] == [
        ["hello"],
        ["hello", "Again"],
    ]
    assert [shape[0] for shape in durable] == [shape[0] for shape in ordinary]


@pytest.mark.parametrize("flags", [(), ("--no-session",)], ids=["sqlite", "memory"])
def test_print_sends_the_ordinary_requests_and_a_reopen_sends_them_once(
    parity, monkeypatch, flags
):
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(parity, monkeypatch, calls=())
    code, streams = run(monkeypatch, parity, "-p", "--no-mcp", *flags, "hello")
    assert (code, streams.stdout) == (0, "done\n"), streams.stderr
    assert [turns(body) for body in bodies(wire)] == FIVE
    systems = [system(body) for body in bodies(wire)]
    assert "Hooked 1." in systems[0]
    assert all("Hooked 2." in text for text in systems[1:])
    if flags:
        assert session_files(parity) == []
        return
    code, streams = run(monkeypatch, parity, "--mode", "json", "--no-mcp", "-c", "more")
    assert code == 0, streams.stderr
    assert turns(bodies(wire)[5]) == [*FIVE[4], ("assistant", "done"), ("user", "more")]


def test_a_hooked_custom_input_keeps_its_text_and_sends_the_hooks_text(
    parity, monkeypatch
):
    """The stored record keeps the text sent; its own run's request carries
    the ``input`` hooks' text (the ordinary accepted input's provider text),
    and a reopen sends the stored text."""
    (parity / "PIPY_CONFIG_HOME" / "extensions" / "follows.py").unlink()
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(parity, monkeypatch, calls=())
    code, streams = run(monkeypatch, parity, "-p", "--no-mcp", "/hk")
    assert code == 0, streams.stderr
    assert [turns(body) for body in bodies(wire)] == [
        [("user", "Rewritten: a")],
        [("user", "rewrite a"), ("assistant", "done"), ("user", "steer b")],
        [
            ("user", "rewrite a"),
            ("assistant", "done"),
            ("user", "steer b"),
            ("assistant", "done"),
            ("user", "Hooked: b"),
        ],
    ]
    code, streams = run(monkeypatch, parity, "-p", "--no-mcp", "-c", "more")
    assert code == 0, streams.stderr
    assert turns(bodies(wire)[-1])[0] == ("user", "rewrite a")


# -- SIGKILL after the second run's admission committed ------------------------------


SECOND_PROGRAM = PRINT_PROGRAM.replace(
    "if any(r['kind']=='pi.generation' for r in rows): barrier(cut)",
    "if sum(r['kind']=='pi.generation' for r in rows)>=2: barrier(cut)",
).replace("'/queue x'", "'hello'")


def test_a_kill_after_the_second_admission_sends_its_run_once(parity, monkeypatch):
    """The steer's run (the second, its system record stored with it) is
    sent once by the recovery and never placed again; the follow-ups and
    the second steer were still in the process's memory and end with it."""
    assert SECOND_PROGRAM.count(">=2: barrier(cut)") == 1
    with Child(SECOND_PROGRAM, str(parity), SUPPORT, "admitted", home=parity) as child:
        before = child.expect("admitted")
        child.kill_child_only()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    assert before["counts"]["providers"] == 1
    (store,) = stores(parity)
    # The hook would queue its inputs again in a new process.
    (parity / "PIPY_CONFIG_HOME" / "extensions" / "follows.py").unlink()
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(parity, monkeypatch, calls=())
    code, streams = run(
        monkeypatch, parity, "--mode", "json", "--no-mcp", "-c", "after"
    )
    assert code == 0, streams.stderr
    recovered, *later = bodies(wire)
    assert turns(recovered) == FIVE[1]
    assert "Hooked 2." in system(recovered)
    sent = [text for _, text in turns(later[0])]
    assert sent[:4] == ["hello", "done", "S 1", "done"]
    for _ in range(2):
        with sdk.open_durable_sync_session(store, workspace=parity / "work") as session:
            texts = [m.decode().content.value for m in session.completed().messages]
            assert texts.count("S 1") == 1 and "Again 1" not in texts
    assert stores(parity) == [store]


# -- the retained handoff ------------------------------------------------------------


def test_a_run_retains_the_first_steer_or_follow_up_held_before_it() -> None:
    """``retain`` takes the first steer or follow-up (steers first) held
    before the taken input's preparation, never a prompt or one held
    later; the retained one goes before everything else."""
    from test_ordinary_extension_inputs import _custom, _routed

    from pipy_harness.native.extension_types import QueuedUserMessage
    from pipy_harness.ordinary_messages import route_queued

    held, _notices = _routed(
        _custom("s1", deliverAs="steer"),
        _custom("f1", deliverAs="followUp"),
        QueuedUserMessage("p1", {}),
    )
    first = held.inputs()[0]
    assert held.prepared(first) is first
    runtime = held._runtime
    runtime.custom_outbox.append(_custom("s2", deliverAs="steer"))
    route_queued(runtime, print, "hook", held)
    held.retain(first)
    held.taken_input(first)
    assert [i.message.content.value for i in held.inputs()] == ["f1", "s2", "p1"]


# -- inputs the agent and session events queue (review round 1) ----------------------


ENDS = r"""
SENT = []
def activate(api):
    def on_end(event, ctx):
        if not SENT:
            SENT.append(1)
            api.send_message(
                {"customType": "note", "content": "F end", "display": False},
                {"deliverAs": "followUp"},
            )
            api.send_user_message("P end")
    api.on("agent_end", on_end)
"""

STARTS = r"""
SENT = []
def activate(api):
    def on_session(event, ctx):
        api.send_message(
            {"customType": "note", "content": "F session", "display": False},
            {"deliverAs": "followUp"},
        )
    def on_start(event, ctx):
        if not SENT:
            SENT.append(1)
            api.send_message(
                {"customType": "note", "content": "S start", "display": False},
                {"deliverAs": "steer"},
            )
    api.on("session_start", on_session)
    api.on("before_agent_start", on_start)
"""


def _only(base, name, source):
    """The workspace with extension ``name`` in place of ``follows``."""
    extensions = base / "PIPY_CONFIG_HOME" / "extensions"
    (extensions / "follows.py").unlink()
    (extensions / f"{name}.py").write_text(source, encoding="utf-8")


def _texts(shapes):
    return [[text for _, text, _ in shape[0]] for shape in shapes]


def test_inputs_an_agent_end_hook_queues_run_after_the_run(parity, monkeypatch):
    """The ordinary loop drains the outboxes before it takes the next
    input, so what an ``agent_end`` hook queued runs once the run ended;
    the durable route takes the outboxes when it admits the held inputs."""
    _only(parity, "ends", ENDS)
    ordinary = _ordinary(parity, monkeypatch, ("hello",))
    durable = _durable(parity, ("hello",))
    assert _texts(ordinary) == [
        ["hello"],
        ["hello", "done", "F end"],
        ["hello", "done", "F end", "done", "P end"],
    ]
    assert durable == ordinary


def test_print_runs_what_an_agent_end_hook_queued(parity, monkeypatch):
    _only(parity, "ends", ENDS)
    monkeypatch.setenv(ENV, "1")
    wire = use_wire(parity, monkeypatch, calls=())
    code, streams = run(monkeypatch, parity, "-p", "--no-mcp", "hello")
    assert code == 0, streams.stderr
    assert [[text for _, text in turns(body)] for body in bodies(wire)] == [
        ["hello"],
        ["hello", "done", "F end"],
        ["hello", "done", "F end", "done", "P end"],
    ]


def test_a_typed_prompts_run_retains_a_follow_up_queued_before_it(parity, monkeypatch):
    """The run a typed prompt starts retains the first extension steer or
    follow-up queued before the prompt (a ``session_start`` follow-up)
    ahead of a steer its ``before_agent_start`` hook queued, as the
    ordinary agent loop's end does."""
    _only(parity, "starts", STARTS)
    ordinary = _ordinary(parity, monkeypatch, ("hello",))
    durable = _durable(parity, ("hello",))
    assert _texts(ordinary) == [
        ["hello"],
        ["hello", "done", "F session"],
        ["hello", "done", "F session", "done", "S start"],
    ]
    assert durable == ordinary


NEXT = r"""
def activate(api):
    def on_input(event, ctx):
        if event.text == "with context":
            api.send_message(
                {"customType": "note", "content": "Context", "display": False},
                {"deliverAs": "nextTurn"},
            )
    def steered(ctx, args):
        api.send_message(
            {"customType": "note", "content": "with context", "display": False},
            {"deliverAs": "steer"},
        )
        api.send_user_message("later")
    api.on("input", on_input)
    api.register_command("nx", "A steer whose input hook queues context", steered)
"""


def test_a_steers_input_hook_context_joins_the_steers_run(parity, monkeypatch):
    """The documented DE44zf difference on an extension steer: the ordinary
    loop drains what the steer's ``input`` hook queued at its next intake,
    so the next-turn context joins the following input's run; the durable
    route joins it to the steer's run, as Pi does (and keeps it in every
    later request, DE44zf)."""
    _only(parity, "next", NEXT)
    ordinary = _ordinary(parity, monkeypatch, ("/nx",))
    durable = _durable(parity, ("/nx",))
    assert _texts(ordinary) == [
        ["with context"],
        ["with context", "done", "later", "Context"],
    ]
    assert _texts(durable) == [
        ["with context", "Context"],
        ["with context", "Context", "done", "later"],
    ]


@pytest.mark.parametrize(
    ("name", "source", "texts"),
    [
        ("ends", ENDS, ["F end", "P end"]),
        ("starts", STARTS, ["F session", "S start"]),
    ],
    ids=["agent-end", "session-start"],
)
def test_rpc_runs_the_event_hooks_inputs_as_the_ordinary_loop(
    parity, monkeypatch, name, source, texts
):
    from test_ordinary_extension_events import _rpc
    from test_ordinary_rpc import ask, ends

    _only(parity, name, source)
    rpc, wire = _rpc(parity, monkeypatch)
    try:
        assert ask(rpc, {"id": "p", "type": "prompt", "message": "hello"})["success"]
        rpc.until(ends(3))
    finally:
        assert rpc.close() == 0
    first, second = texts
    assert [[text for _, text in turns(body)] for body in bodies(wire)] == [
        ["hello"],
        ["hello", "done", first],
        ["hello", "done", first, "done", second],
    ]


def test_the_line_mode_runs_what_a_recovered_runs_agent_end_hook_queued(
    parity, monkeypatch
):
    """The startup resume of an unfinished run runs its ``agent_end``
    hooks; what they queued runs before the reader waits (review round 2:
    it waited for another line and ended with EOF)."""
    from test_ordinary_extension_messages import _lines, _no_editor

    (parity / "PIPY_CONFIG_HOME" / "extensions" / "follows.py").unlink()
    monkeypatch.setenv(ENV, "1")
    _no_editor(monkeypatch)
    wire = use_wire(parity, monkeypatch, calls=())
    code, shown = _lines(monkeypatch, parity, "first\n")
    assert code == 0, shown
    (store,) = stores(parity)
    with sdk.open_durable_sync_session(store, workspace=parity / "work") as session:
        session.submit("hello")
    (parity / "PIPY_CONFIG_HOME" / "extensions" / "ends.py").write_text(
        ENDS, encoding="utf-8"
    )
    code, shown = _lines(monkeypatch, parity, "", "-c")
    assert code == 0, shown
    assert [[text for _, text in turns(body)] for body in bodies(wire)][1:] == [
        ["first", "done", "hello"],
        ["first", "done", "hello", "done", "F end"],
        ["first", "done", "hello", "done", "F end", "done", "P end"],
    ]


TYPED = r"""
from pipy_harness.extensions import InputHandled
SENT = []
def activate(api):
    def on_input(event, ctx):
        if event.text == "first":
            api.send_message(
                {"customType": "note", "content": "FH", "display": False},
                {"deliverAs": "followUp"},
            )
        if event.text == "handled":
            return InputHandled()
    def on_start(event, ctx):
        if not SENT:
            SENT.append(1)
            api.send_message(
                {"customType": "note", "content": "SB", "display": False},
                {"deliverAs": "steer"},
            )
    api.on("input", on_input)
    api.on("before_agent_start", on_start)
"""


def test_a_prompt_carries_where_it_was_taken_past_a_later_input(parity, monkeypatch):
    """A typed prompt's run retains only what was held before the prompt was
    taken, also when another input meets the hooks before it is admitted
    (the editor's prompt waits for the view; review round 2: one shared
    mark was overwritten, and the run retained its own hook's follow-up
    ahead of its ``before_agent_start`` steer)."""
    _only(parity, "typed", TYPED)
    ordinary = _ordinary(parity, monkeypatch, ("first",))
    assert _texts(ordinary) == [
        ["first"],
        ["first", "done", "SB"],
        ["first", "done", "SB", "done", "FH"],
    ]
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(ENV, "1")
        seen = record_requests(patch)
        with sdk.create_product_session(
            workspace=parity / "work", provider=profile(parity, CountedWire(parity, ()))
        ) as session:
            first = session._expand("first")
            assert session._expand("handled") is None
            session.submit_input(first)
    assert [_shape(request) for request in seen] == ordinary


def test_a_replayed_prompt_retains_nothing(parity, monkeypatch):
    """A known request replays its receipt (with its run's generation): it
    starts no run, so nothing held is retained (review round 2)."""
    from test_ordinary_extension_inputs import _custom

    (parity / "PIPY_CONFIG_HOME" / "extensions" / "follows.py").unlink()
    monkeypatch.setenv(ENV, "1")
    with sdk.create_product_session(
        workspace=parity / "work", provider=profile(parity, CountedWire(parity, ()))
    ) as session:
        sync = session._sync
        held = sync._product._next_turn
        first = sync.submit("a", request_id="r1")
        session._settled(first.submission_id)
        held._runtime.custom_outbox.append(_custom("F", deliverAs="followUp"))
        again = sync.submit("a", request_id="r1")
        assert again == first
        held._runtime.custom_outbox.append(_custom("S", deliverAs="steer"))
        held.take_outboxes()
        assert [i.message.content.value for i in held.inputs()] == ["S", "F"]


def test_a_replayed_held_input_retains_nothing(parity, monkeypatch):
    """A held input whose request committed replays; its run is not
    started again, so the follow-up held before it is not retained ahead
    of the steer its ``input`` hook queued (review round 2)."""
    from test_ordinary_extension_inputs import _custom

    (parity / "PIPY_CONFIG_HOME" / "extensions" / "follows.py").unlink()
    monkeypatch.setenv(ENV, "1")
    with sdk.create_product_session(
        workspace=parity / "work", provider=profile(parity, CountedWire(parity, ()))
    ) as session:
        sync = session._sync
        product = sync._product
        held = product._next_turn
        held._runtime.custom_outbox.extend(
            [_custom("steer a", deliverAs="steer"), _custom("F", deliverAs="followUp")]
        )
        held.take_outboxes()
        steer = held.inputs()[0]
        committed = sync.submit("steer a", request_id=steer.key)
        session._settled(committed.submission_id)
        replayed, started = sync._call(product.admit_held_inputs)
        assert replayed == committed
        assert [i.message.content.value for i in held.inputs()] == ["F"]
        session._settled(started.submission_id)
        texts = [m.decode().content.value for m in sync.completed().messages]
    assert texts[-2] == "Hooked: a"


# -- the admission decides the retained handoff (review round 3) ----------------------


def _both(sync, first, second):
    """``first`` and ``second`` called together on the product's loop."""
    import asyncio

    async def both():
        return await asyncio.gather(first(), second(), return_exceptions=True)

    return sync._call(both)


def test_a_keyed_submit_keeps_its_call_order(parity, monkeypatch):
    """A keyed prompt and an unkeyed one called together are admitted in
    call order: the first starts the run, the second is refused ``busy``
    (review round 3: the replay lookup before the admission let the later
    call start first)."""
    from pipy_harness.sdk import DurableProductError

    (parity / "PIPY_CONFIG_HOME" / "extensions" / "follows.py").unlink()
    monkeypatch.setenv(ENV, "1")
    with sdk.create_product_session(
        workspace=parity / "work", provider=profile(parity, CountedWire(parity, ()))
    ) as session:
        sync = session._sync
        product = sync._product
        first, second = _both(
            sync,
            lambda: product.submit("a", request_id="k", when_busy="reject"),
            lambda: product.submit("b", when_busy="reject"),
        )
        assert first.generation_task_id is not None, first
        assert isinstance(second, DurableProductError) and second.code == "busy"
        session._settled(first.submission_id)


def test_two_submits_of_one_request_retain_once(parity, monkeypatch):
    """Two calls with the same request key start one run: only the commit
    that started it retains a handoff (review round 3: both retained)."""
    from test_ordinary_extension_inputs import _custom

    (parity / "PIPY_CONFIG_HOME" / "extensions" / "follows.py").unlink()
    monkeypatch.setenv(ENV, "1")
    with sdk.create_product_session(
        workspace=parity / "work", provider=profile(parity, CountedWire(parity, ()))
    ) as session:
        sync = session._sync
        product = sync._product
        held = product._next_turn
        held._runtime.custom_outbox.extend(
            [_custom("F1", deliverAs="followUp"), _custom("F2", deliverAs="followUp")]
        )
        first, second = _both(
            sync,
            lambda: product.submit("a", request_id="k"),
            lambda: product.submit("a", request_id="k"),
        )
        assert first == second
        held._runtime.custom_outbox.append(_custom("S", deliverAs="steer"))
        held.take_outboxes()
        assert [i.message.content.value for i in held.inputs()] == ["F1", "S", "F2"]
        session._settled(first.submission_id)


@pytest.mark.parametrize("inputs", [True, False], ids=["input-hooks", "no-input-hook"])
def test_a_busy_line_that_becomes_a_prompt_keeps_where_it_was_taken(inputs):
    """A line typed during a run (meeting the ``input`` hooks, if any); when
    the run already ended it runs as the next prompt, carrying where the
    route took it (review round 3: the prompt took a new mark after the
    hooks; round 4: also without an ``input`` hook)."""
    from concurrent.futures import Future

    from pipy_harness import durable_tui
    from pipy_harness.native.ui.components.input_editor import EditingAction

    class Hooks:
        marks = iter((7, 9))

        def has_input_hooks(self):
            return inputs

        def intake(self):
            return next(self.marks)

        def input(self, text):
            return text

    def done(value):
        future: Future = Future()
        future.set_result(value)
        return future

    prompts = []

    class Session:
        _binding = type("B", (), {"hooks": Hooks()})()
        _resolve = None

        def __init__(self):
            self._later: list = []
            self._worker = type("W", (), {"schedule": lambda _w, work: done(work())})()

        busy_input = durable_tui.DurableTerminalSession.busy_input
        _queued_input = durable_tui.DurableTerminalSession._queued_input
        take_later = durable_tui.DurableTerminalSession.take_later

        def _view_refused(self):
            return False

        def _queue(self, admitted, mode):
            return "later"

        def prompt(self, text, **options):
            prompts.append((text, options))

    session = Session()
    session.busy_input(EditingAction.FOLLOW_UP, "late")
    ui = type("U", (), {"read_line": lambda _u, _p: ""})()
    durable_tui._prompts(ui, session)
    expected = {"hooked": True, "mark": 7, "typed": "late"} if inputs else {"mark": 7}
    assert prompts == [("late", expected)]


def test_a_replay_during_a_run_leaves_the_outboxes(parity, monkeypatch):
    """A replayed request while a run executes takes nothing from the
    outboxes: a ``triggerTurn`` message sent before is routed once no run
    executes and starts its run then (review round 4: the replay's intake
    took it during the run, which dropped it)."""
    from test_ordinary_extension_inputs import _custom

    (parity / "PIPY_CONFIG_HOME" / "extensions" / "follows.py").unlink()
    monkeypatch.setenv(ENV, "1")
    with sdk.create_product_session(
        workspace=parity / "work", provider=profile(parity, CountedWire(parity, ()))
    ) as session:
        sync = session._sync
        held = sync._product._next_turn
        first = sync.submit("a", request_id="k")
        session._settled(first.submission_id)
        outbox = held._runtime.custom_outbox
        outbox.append(_custom("T", triggerTurn=True))
        with monkeypatch.context() as running:
            running.setattr(held, "_executing", lambda: True)
            assert sync.submit("a", request_id="k") == first
            assert len(outbox) == 1
        held.take_outboxes()
        assert [i.message.content.value for i in held.inputs()] == ["T"]


# -- review round 5 ------------------------------------------------------------------


def test_the_outboxes_are_routed_as_idle_when_taken_idle() -> None:
    """A run that starts between the idle check and the drain does not
    turn the messages taken into ones sent during a run: they are routed
    by the decision that took them (review round 5: a ``triggerTurn``
    message was dropped as unrouted)."""
    from test_ordinary_extension_inputs import _custom, _routed

    held, notices = _routed()
    states = iter([False])
    held.bind(lambda: next(states, True))
    held._runtime.custom_outbox.append(_custom("T", triggerTurn=True))
    held.take_outboxes()
    assert [i.message.content.value for i in held.inputs()] == ["T"]
    assert notices == []


def test_a_mark_taken_before_a_session_transition_is_taken_again() -> None:
    """A line deferred past a session switch carries the outgoing
    session's mark; the intake takes the replacement's outboxes and a mark
    of its own (review round 5: it skipped them, so a ``session_start``
    message missed the first request)."""
    from test_ordinary_extension_inputs import _custom, _routed

    held, _notices = _routed()
    old = held.intake()
    held.clear()
    held._runtime.custom_outbox.append(_custom("F", deliverAs="followUp"))
    mark = held.intake(old)
    assert mark != old
    assert [i.message.content.value for i in held.inputs()] == ["F"]
    held.retain_before(mark)
    held._runtime.custom_outbox.append(_custom("S", deliverAs="steer"))
    held.take_outboxes()
    assert [i.message.content.value for i in held.inputs()] == ["F", "S"]
    # A mark of the current session is kept.
    assert held.intake(mark) == mark


def test_the_editor_takes_the_outboxes_for_a_deferred_line() -> None:
    """The editor's intake of a line that carries a mark still takes the
    outboxes and lets the route check the mark (review round 5)."""
    from pipy_harness import durable_tui

    calls = []

    class Hooks:
        def intake(self, mark=None):
            calls.append(mark)
            return 11

    session = object.__new__(durable_tui.DurableTerminalSession)
    session._binding = type("B", (), {"hooks": Hooks()})()
    assert session._intake(7) == 11
    assert calls == [7]
