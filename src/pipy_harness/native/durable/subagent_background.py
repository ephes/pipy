"""Background subagents, an opt-in extension (DE31f).

Pi durable v1.5.0 (f9a26365) ``test/examples/22-subagent-background.ts``:
one ``subagent`` tool lets the main agent start named subagents, message
them (steer or follow up), stop them and list them. Each subagent is its own
conversation; the main conversation's ``app.subagents`` document maps names
to conversations and records the reporters each call started.

* A subagent's conversation is owned by an **anchor**: a background task of
  the main conversation that ends at once. The child outlives the main
  agent's turns; an ordinary abort and idle wait of the main conversation
  stop at the background anchor, ``abort(background=True)`` reaches past it.
* A **reporter** (a background task of the main conversation) delivers one
  message to a subagent as a keyed input (``subagent:<reporterId>``), waits
  for it on its owned drain (DE31c, reached below the main conversation,
  DE31f ``conversation_drain.reaches``), records the answer as reported in
  one commit and posts the report to the main conversation as a keyed
  follow-up input (``subagent-report:<reporterId>``). After a restart it
  reruns its phase and gets both submissions back.
* The tool is replay-unsafe, as Pi's: repeating ``stop`` could stop newer
  work, so an interrupted call ends with an error result.

A reporter waiting for its subagent parks (DE31i, ``background_lane``):
it leaves the scheduler's main slot, so the main agent answers beside it
and its ``stop`` reaches the work the reporter waits for, as in Pi, which
runs them side by side. Nothing installs the extension by default.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, cast

from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult

from .agent import AgentChange, ListEdit
from .documents import Doc, define_doc
from .registry import Extension
from .tasks import Task, define_task

if TYPE_CHECKING:
    from .generation_agent import DurableTool
    from .scheduler import TaskRuntime, TaskTx
    from .tool_conversations import DurableToolApi
    from .tool_execution import ToolRegistration

    Tree = dict[str, Any]

BACKGROUND_EXTENSION = "subagent-tools"
IMPLEMENTATION = "pipy.durable.subagent-background"
REVISION = "1"
ACTIONS = ("spawn", "send", "stop", "status")

SUBAGENTS: Doc[dict[str, Any]] = define_doc(
    "app.subagents",
    1,
    "conversation",
    lambda: {"agents": {}, "reporters": {}},
    "latest",
    # A fork of the main conversation starts without subagents.
    "initial",
    checkpoint_when=lambda _value, _ops, _info: False,
)

BACKGROUND_SUBAGENT_TOOL = ToolDefinition(
    "subagent",
    "Manage persistent subagents that work in the background. Actions: spawn "
    "(name, message), send (name, message; followUp: true queues it after the "
    "current answer instead of steering), stop (name: aborts its current "
    "work), status (name, or all subagents without one). Answers are "
    "reported back to you when they arrive.",
    {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "name": {"type": "string"},
            "message": {"type": "string"},
            "followUp": {"type": "boolean"},
        },
        "required": ["action"],
        "additionalProperties": False,
    },
)

_DONE = {"status": "terminal", "outcome": {"status": "completed", "result": None}}
_ABORTED = {"status": "terminal", "outcome": {"status": "aborted"}}


async def _aborted(_row: Tree, runtime: TaskRuntime, _context: Any) -> None:
    await runtime.commit(lambda _tx, _current: _ABORTED)


async def _anchor_done(_row: Tree, runtime: TaskRuntime, _context: Any) -> None:
    await runtime.commit(lambda _tx, _current: _DONE)


ANCHOR: Task[Any, Any, Any] = define_task(
    "app.subagent-anchor",
    1,
    lambda _input: {"phase": "done"},
    {"done": _anchor_done},
    _aborted,
)


def _text(entry: Any) -> str:
    """The assistant text of an answer entry."""
    from pipy_harness.native.agent.messages import AgentAssistantMessage

    from .canonical_codec import decode_canonical

    if entry is None:
        return ""
    model = entry.to_tree().get("model") or ()
    message = decode_canonical(model[0]) if model else None
    if type(message) is not AgentAssistantMessage:
        return ""
    return message.content.value


async def _deliver(row: Tree, runtime: TaskRuntime, _context: Any) -> None:
    """Send the message, wait for its answer, and decide what to report."""
    data = row["input"]
    name, cid = data["name"], data["conversationId"]
    subagent = await runtime.conversation(cid)
    if subagent is None:
        raise RuntimeError(f"Subagent conversation {cid} is missing")
    draft = {
        "type": "input",
        "content": data["message"],
        # While the subagent is busy, a steer reaches it at its next step
        # and a follow-up after its current answer.
        "whenBusy": "followUp" if data["followUp"] else "steer",
        "requestId": f"subagent:{row['id']}",
    }
    settled = await (await subagent.submit(draft)).wait()

    async def decide(tx: TaskTx, _current: Tree) -> Tree:
        # One commit decides the report and records the answer as
        # delivered, so a restart does not decide again.
        def following(report: str | None = None) -> Tree:
            checkpoint: Tree = {"phase": "report"}
            if report is not None:
                checkpoint["report"] = report
            return {"status": "running", "checkpoint": checkpoint}

        if settled["status"] == "unanswered":
            # ``aborted``: stopped, or withdrawn while queued.
            reason = settled.get("reason")
            if reason == "aborted":
                return following()
            return following(f"[subagent {name} failed: {reason}]")
        if settled.get("type") != "input":
            return following()
        state = await tx.doc(SUBAGENTS)
        agent = state["agents"][name]
        if settled["answer"] in agent["reported"]:
            return following()
        agent["reported"].append(settled["answer"])
        answer = await tx.entry(settled["answer"])
        return following(f"[subagent {name} answered, no reply needed] {_text(answer)}")

    await runtime.commit(decide)


async def _report(row: Tree, runtime: TaskRuntime, _context: Any) -> None:
    """Post the report as a follow-up input of the main conversation: it
    starts a run when the main agent is idle, or waits for its answer."""
    report = row["state"]["checkpoint"].get("report")
    if report is not None:
        main = await runtime.conversation(runtime.conversation_id)
        assert main is not None, "a task's own conversation exists"
        await main.submit(
            {
                "type": "input",
                "content": report,
                "whenBusy": "followUp",
                "requestId": f"subagent-report:{row['id']}",
            }
        )
    await runtime.commit(lambda _tx, _current: _DONE)


REPORTER: Task[Any, Any, Any] = define_task(
    "app.subagent-reporter",
    1,
    lambda _input: {"phase": "deliver"},
    {"deliver": _deliver, "report": _report},
    _aborted,
)


def _arguments(
    arguments: Mapping[str, Any],
) -> tuple[str, str | None, str | None, bool]:
    """Pi's parameters: ``action`` and the optional ``name``, ``message``
    and ``followUp``; anything else fails the call before its first commit."""
    allowed = {"action", "name", "message", "followUp"}
    action = arguments.get("action")
    name = arguments.get("name")
    message = arguments.get("message")
    follow_up = arguments.get("followUp", False)
    if (
        not set(arguments) <= allowed
        or action not in ACTIONS
        or (name is not None and type(name) is not str)
        or (message is not None and type(message) is not str)
        or type(follow_up) is not bool
    ):
        raise ValueError("subagent takes action, name, message and followUp")
    return cast(str, action), name, message, follow_up


def _registry(api: DurableToolApi) -> Tree:
    """The main conversation's ``app.subagents`` value."""

    async def read(tx: TaskTx) -> Tree:
        return cast("Tree", (await tx.doc(SUBAGENTS)).snapshot().thaw())

    return cast("Tree", api.commit(read))


def _status(api: DurableToolApi, agents: Mapping[str, Any], name: str | None) -> str:
    from .conversation_handles import _busy

    names = list(agents) if name is None else [name]
    found = [(each, agents[each]["conversationId"]) for each in names if each in agents]

    async def read(tx: TaskTx) -> list[bool]:
        # A subagent works while its conversation has a live generation.
        return [await _busy(tx._tx, cid) for _each, cid in found]

    busy = cast("list[bool]", api.commit(read)) if found else []
    lines = [
        f"{each}: {'working' if working else 'idle'}"
        for (each, _cid), working in zip(found, busy, strict=True)
    ]
    return "\n".join(lines) if lines else "No subagents."


def _start(
    api: DurableToolApi, action: str, name: str, message: str, follow_up: bool
) -> str:
    """spawn and send: one commit starts a reporter for the message."""

    async def change(tx: TaskTx) -> str:
        state = await tx.doc(SUBAGENTS)
        if action == "spawn":
            if name in state["agents"]:
                return f"{name} already exists; use send."
            anchor = await tx.create_conversation_task(ANCHOR, None, background=True)
            # Owned by a task of the main conversation: a copy of its agent.
            child = await tx.create_conversation(anchor)
            # Subagents cannot start subagents, and know who they are.
            await tx.configure(
                child.id,
                AgentChange(
                    extensions=ListEdit(remove=[BACKGROUND_EXTENSION]),
                    instructions=(
                        f'You are the subagent "{name}". '
                        "Answer the main agent's requests."
                    ),
                ),
            )
            state["agents"][name] = {"conversationId": child.id, "reported": []}
        reporter_input = {
            "name": name,
            "conversationId": state["agents"][name]["conversationId"],
            "message": message,
            "followUp": action == "send" and follow_up,
        }
        reporter = await tx.create_conversation_task(
            REPORTER, reporter_input, background=True
        )
        state["reporters"][str(api.task_id)] = reporter
        return f"Sent to {name}." if action == "send" else f"Started {name}."

    return cast(str, api.commit(change))


class BackgroundSubagentTool:
    """Example 22's ``subagent`` tool as a native tool port."""

    definition = BACKGROUND_SUBAGENT_TOOL

    def invoke(self, request: Any, context: Any) -> ToolExecutionResult:
        api: DurableToolApi | None = getattr(context, "api", None)
        if api is None:
            raise RuntimeError("The subagent tool runs only as a durable tool")
        action, name, message, follow_up = _arguments(request.arguments)

        def reply(text: str, conversation_id: int | None = None) -> ToolExecutionResult:
            details = (
                None
                if conversation_id is None or name is None
                else {"name": name, "conversationId": conversation_id}
            )
            return ToolExecutionResult(
                request.tool_request_id,
                text,
                provider_correlation_id=request.provider_correlation_id,
                details=details,
            )

        agents = _registry(api)["agents"]
        if action == "status":
            return reply(_status(api, agents, name))
        if name is None:
            return reply(f"{action} needs a name.")
        agent = agents.get(name)
        if action != "spawn" and agent is None:
            return reply(f"No subagent named {name}.")
        if action == "stop":
            # Aborts the subagent's current answer and tools and drops its
            # queued messages. It stays usable.
            assert agent is not None
            handle = api.conversation(agent["conversationId"])
            if handle is None:
                raise RuntimeError("Subagent conversation is missing")
            handle.abort()
            return reply(f"Stopped {name}.", agent["conversationId"])
        if message is None:
            return reply(f"{action} needs a message.")
        result = _start(api, action, name, message, follow_up)
        current = _registry(api)["agents"].get(name)
        return reply(result, None if current is None else current["conversationId"])


def background_subagent_registration() -> ToolRegistration:
    """The tool's replay-unsafe registration."""
    from .tool_execution import ToolRegistration

    return ToolRegistration(
        BackgroundSubagentTool(), IMPLEMENTATION, REVISION, "unsafe"
    )


def background_subagent_tool() -> DurableTool:
    """The registry tool that runs its own registration."""
    from .tool_resolution import executable_tool

    return executable_tool(background_subagent_registration())


def background_subagent_extension() -> Extension[DurableTool]:
    """The ``subagent-tools`` extension: the tool and the anchor and reporter
    tasks, so pending reporters resume after a restart once a host installs
    it again. Its tool shares the ``subagent`` name with DE31e's foreground
    extension; a registry installs one of them."""
    return Extension(
        BACKGROUND_EXTENSION,
        tools=(background_subagent_tool(),),
        tasks=(ANCHOR, REPORTER),
    )


__all__ = [
    "ANCHOR",
    "BACKGROUND_EXTENSION",
    "BACKGROUND_SUBAGENT_TOOL",
    "REPORTER",
    "SUBAGENTS",
    "BackgroundSubagentTool",
    "background_subagent_extension",
    "background_subagent_registration",
    "background_subagent_tool",
]
