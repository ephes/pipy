"""The environment of a call (DE32b2).

Adapted from Pi durable ``harness/harness.ts`` (``buildEnv``),
``harness/tool.ts`` (the environment built for each execution),
``harness/generation.ts`` (the prompt input's ``env``) and
``tools/env.ts`` (``requireEnv``) at release 1.5.0
(f9a26365568127461c47a07a37dcb42c140a3ac5), MIT Copyright (c) 2025 Mario
Zechner; see UPSTREAM-LICENSE.txt.

The Session's builder is the one ``Conversations(env=...)`` takes (Pi
``HarnessOptions.env``); a Session without one builds no environment, so
``ToolContext.env`` and ``PromptInput.env`` are ``None``.

* A tool call builds its environment when it executes, from the
  conversation's committed agent ``cwd`` at that time, so a rerun after
  recovery gets the environment of the ``cwd`` at rerun. A builder that
  raises fails the call as a raising tool does (``tool_error``, the fixed
  ``invocation_exception`` cause); the tool does not run.
* A generation builds one for each preparation, before the sections
  render. A builder that raises is reported to the agent source's sink as a
  :class:`HostCallbackError` (``callback == "env"``) and the sections render
  without an environment.

The builder runs on the scheduler's loop, never on the Session line; it may
return an awaitable. Only the builder's own raise gets this handling: the
committed read of the agent ``cwd`` happens first, and a Session read that
fails propagates as any read failure does.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, cast

from . import conversation_host as host
from .env.types import ExecutionEnv

if TYPE_CHECKING:
    from .scheduler import TaskRuntime

ENV_CALLBACK = "env"


class HostCallbackError(Exception):
    """A host callback raised (Pi report kind ``host_error``): ``callback``
    names it and ``error`` (also ``__cause__``) is what it raised."""

    def __init__(self, callback: str, error: BaseException) -> None:
        super().__init__(f"Host callback {callback} failed")
        self.callback = callback
        self.error = error
        self.__cause__ = error


async def _builder(
    runtime: TaskRuntime,
) -> Callable[[], Awaitable[ExecutionEnv | None]] | None:
    """The Session's builder bound to the task's conversation and its
    current agent ``cwd`` (read here, outside the builder's failure
    handling: a Session read that fails propagates); ``None`` without one."""
    from .agent import AGENT_DOC

    session = runtime._scheduler._session
    build = session._cache.env
    if build is None:
        return None
    found = await session.asnapshot(AGENT_DOC, conversation_id=runtime.conversation_id)
    target = host._target(session, runtime.conversation_id, host._agent_state(found))

    async def call() -> ExecutionEnv | None:
        built = build(target)
        if inspect.isawaitable(built):
            built = await built
        return cast("ExecutionEnv | None", built)

    return call


# What :func:`tool_env` answers when the builder raised.
NO_ENV = object()


async def tool_env(runtime: TaskRuntime) -> object:
    """Pi ``runtime.env`` for a tool call as it executes: the environment,
    ``None`` without a builder, or :data:`NO_ENV` when the builder raised
    (the call then fails without running)."""
    call = await _builder(runtime)
    if call is None:
        return None
    try:
        return await call()
    except Exception:  # noqa: BLE001 - the fixed invocation cause, as a raising tool
        return NO_ENV


async def prompt_env(
    runtime: TaskRuntime, report: Callable[[BaseException, str | None], None]
) -> ExecutionEnv | None:
    """The environment of one preparation; a raising builder is reported
    (an error after cancellation propagates) and gives ``None``."""
    call = await _builder(runtime)
    if call is None:
        return None
    try:
        return await call()
    except Exception as error:
        if runtime.signal.cancelled:
            raise
        report(HostCallbackError(ENV_CALLBACK, error), None)
        return None


def require_env(context: object) -> ExecutionEnv:
    """Pi ``requireEnv``: the call's environment, or a raise without one."""
    env = getattr(context, "env", None)
    if env is None:
        raise RuntimeError("No execution environment is configured")
    return cast(ExecutionEnv, env)
