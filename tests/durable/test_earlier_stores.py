"""Sessions an earlier pipy wrote and a crash cut off, opened by this one.

``tests/fixtures/durable/earlier/f263b4073-*.sql`` are the product stores of the
last commit before pipy durable moved to Pi 1.12. A process of that commit wrote
each one and killed itself (SIGKILL). They are kept as SQL so that a
change of them can be read; ``@ROOT@`` stands for the workspace, also where the
store keeps text as hex.

Never write them with the current code. To add a commit's stores, run this file
in a checkout of that commit (``-P`` leaves this checkout's helpers out)::

    PYTHONPATH=tests/durable:tests uv run python -P \\
        <this checkout>/tests/durable/test_earlier_stores.py <commit>
"""

import asyncio
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
from contextlib import closing
from pathlib import Path

import pytest
from test_product_session import profile
from tool_support import CountedWire, database

from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.tools.base import ToolDefinition, ToolExecutionResult
from pipy_harness.sdk import (
    create_durable_product_session,
    open_durable_product_session,
)

FIXTURES = Path(__file__).parents[1] / "fixtures" / "durable" / "earlier"
CASES = ("done", "queued", "safe", "unsafe", "followup")
MARK = "@ROOT@"


class Port:
    definition = ToolDefinition(
        "keyed",
        "keyed",
        {"type": "object", "properties": {"x": {"type": "integer"}}},
    )

    def __init__(self, body):
        self.body, self.runs = body, 0

    def invoke(self, request, _context):
        self.runs += 1
        self.body()
        return ToolExecutionResult(
            request.tool_request_id,
            "x",
            provider_correlation_id=request.provider_correlation_id,
        )


def options(root, case, port):
    database(root)
    replay = "unsafe" if case == "unsafe" else "safe"
    return {
        "workspace": root,
        "profile": profile(root, CountedWire(root, ("keyed",))),
        "tools": {"keyed": ToolRegistration(port, "test.job", "1", replay)},
    }


# -- opening them ---------------------------------------------------------------


def restore(case, root):
    """The store as it was written, now of the workspace ``root``."""
    (path,) = FIXTURES.glob(f"*-{case}.sql")
    text = path.read_text(encoding="utf-8")
    here = str(root)
    text = text.replace(MARK.encode().hex(), here.encode().hex()).replace(MARK, here)
    with closing(sqlite3.connect(root / "product.sqlite")) as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(text)


@pytest.mark.parametrize("case", CASES)
def test_this_pipy_goes_on_with_a_session_of_an_earlier_one(
    tmp_path, monkeypatch, case
):
    from test_tool_boundaries import isolated

    isolated(monkeypatch, tmp_path)
    root = tmp_path.resolve()
    restore(case, root)
    port = Port(lambda: None)

    async def scenario():
        async with await open_durable_product_session(
            root / "product.sqlite", **options(root, case, port)
        ) as product:
            if case == "done":
                assert (await product.inspect()).tasks == ()
                await product.submit("again")
            result = await product.resume()
            assert (result.status, result.inspection.outcome) == (
                "terminal",
                "completed",
            )
            # The session takes further inputs.
            await product.submit("later")
            assert (await product.resume()).inspection.outcome == "completed"

    asyncio.run(asyncio.wait_for(scenario(), 60))
    # The wire asks for the tool until the history has a result of it. A safe
    # call that was cut off runs again; an unsafe one never does.
    assert port.runs == (0 if case in ("done", "unsafe") else 1)
    with closing(sqlite3.connect(root / "effects.sqlite")) as db:
        bodies = [json.loads(body) for (body,) in db.execute("SELECT * FROM providers")]
    # The model still reads what the earlier pipy stored.
    texts = [str(m.get("content")) for m in bodies[-1]["messages"]]
    assert any("input" in text for text in texts) and "later" in texts[-1]
    # The input queued behind the cut run got its turn.
    assert any("second" in text for text in texts) == (case == "followup")


# -- writing them, with the earlier pipy ----------------------------------------


async def write(root, case):
    entered = threading.Event()

    def body():
        entered.set()
        if case != "done":
            threading.Event().wait(60)

    product = await create_durable_product_session(
        root / "product.sqlite", **options(root, case, Port(body))
    )
    await product.submit("input")
    if case == "done":
        assert (await product.resume()).inspection.outcome == "completed"
    elif case != "queued":
        running = asyncio.create_task(product.resume())
        assert await asyncio.to_thread(entered.wait, 30), running
        if case == "followup":
            await product.submit("second")
    os.kill(os.getpid(), signal.SIGKILL)
    threading.Event().wait(30)


def readable(blob):
    text = bytes.fromhex(blob.group(1)).decode().replace("'", "''")
    return f"CAST('{text}' AS BLOB)"


def dump(root):
    with closing(sqlite3.connect(root / "product.sqlite")) as db:
        lines = [re.sub(r"X'([0-9A-F]*)'", readable, line) for line in db.iterdump()]
        for name in ("application_id", "user_version"):
            ((value,),) = db.execute(f"PRAGMA {name}")
            lines.append(f"PRAGMA {name} = {value};")
    text = "\n".join(lines) + "\n"
    here = str(root)
    return text.replace(here.encode().hex(), MARK.encode().hex()).replace(here, MARK)


def main(commit):
    FIXTURES.mkdir(exist_ok=True)
    for case in CASES:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            for variable in ("HOME", "PIPY_AUTH_DIR", "PIPY_CONFIG_HOME"):
                os.environ[variable] = str(root / variable)
            done = subprocess.run(
                [sys.executable, "-P", __file__, "--write", str(root), case],
                check=False,
            )
            assert done.returncode == -signal.SIGKILL, case
            (FIXTURES / f"{commit}-{case}.sql").write_text(dump(root), encoding="utf-8")


if __name__ == "__main__":
    if sys.argv[1] == "--write":
        asyncio.run(write(Path(sys.argv[2]), sys.argv[3]))
    else:
        main(sys.argv[1])
