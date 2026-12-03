"""DE25c2: the recovery catalog bounds a product agent's offer (DE25c1).

The DE13c1 subprocess recovery harness (``interrupted_cut_support``), with
an agent source offering the saved tools in its own order: a run killed in
its tool's effect is resumed cold under a catalog that withdrew ``keyed``.
The recovered request offers the agent's tools in the agent's order that
the narrowed catalog still authorizes, never the withdrawn one (a fresh run
under a changed catalog is refused, so only recovery reaches this).
"""

from __future__ import annotations

import json
import signal

from interrupted_cut_support import SAVED_NAMES, counts, provider_bodies
from sqlite_child_support import Child

AGENT_ORDER = ("unused", "keyed", "later")

CODE = r"""
import functools
from pathlib import Path
import interrupted_cut_support as support
from test_product_agent_recovery import agent_for
root = Path(sys.argv[1])
for name in ("create_durable_product_session", "open_durable_product_session"):
    setattr(
        support, name, functools.partial(getattr(support, name), agent=agent_for(root))
    )
support.child_main(root, sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5], say)
"""


def agent_for(root):
    """The coding extension declaring the saved tools in ``AGENT_ORDER``."""
    from interrupted_cut_support import registry

    from pipy_harness.native.durable.generation_agent import AgentSource, DurableTool
    from pipy_harness.native.durable.registry import Extension, Registry

    saved = registry(root)
    tools: Registry[DurableTool] = Registry()
    tools.install(
        Extension(
            "coding",
            tools=tuple(DurableTool(saved[n].port.definition) for n in AGENT_ORDER),
        )
    )
    return AgentSource(tools)


def offered(body):
    return [tool["function"]["name"] for tool in body.get("tools", ())]


def test_a_narrowed_catalog_bounds_the_agent_offer_on_recovery(tmp_path):
    with Child(
        CODE, str(tmp_path), "start", "safe", "same", "effect", home=tmp_path
    ) as child:
        child.expect("admitted")
        assert child.expect("cut")["stage"] == "effect"
        child.kill_group()
        assert child.wait() == -signal.SIGKILL
        child.wait_stdout_eof()
    before = counts(tmp_path)
    assert sorted(AGENT_ORDER) == sorted(SAVED_NAMES)
    (first,) = provider_bodies(tmp_path)
    assert offered(first) == list(AGENT_ORDER)
    with Child(
        CODE, str(tmp_path), "resume", "safe", "missing", "", home=tmp_path
    ) as child:
        result = child.next_event()
        assert result["event"] == "result", result
        assert result["status"] == "terminal", result
        child.expect("closed")
        assert child.wait() == 0
        child.wait_stdout_eof()
    after = counts(tmp_path)
    # The interrupted call was not run again; one more request was sent.
    assert after["calls"] == before["calls"]
    assert after["providers"] == before["providers"] + 1
    last = provider_bodies(tmp_path)[-1]
    assert offered(last) == ["unused", "later"]
    observed = [
        json.loads(line)
        for line in (tmp_path / "request-snapshots.jsonl").read_text().splitlines()
    ]
    assert observed[-1]["available_tools"] == ["unused", "later"]
