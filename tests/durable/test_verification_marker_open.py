"""Run the product opener immediately preceding DE13e against the same store."""

import asyncio
import subprocess
import sys
from pathlib import Path

from c2_historical_join_support import graph, minimal_env
from interrupted_cut_support import archived_git_source
from test_verify_blocked import opened
from verify_blocked_support import NONCE, held

OLD_OPEN = """
import asyncio, sys
from pathlib import Path
src, root, backend, expected = sys.argv[1:]
src, root = Path(src), Path(root)
sys.path[:0] = [str(src / "src"), str(src / "tests/durable")]
from c2_historical_join_support import graph
from historical_evidence_support import mirror
from pipy_harness import durable_product_api as api
assert Path(api.__file__).is_relative_to(src / "src")
path = root / "product.sqlite"
if backend == "memory":
    memory = mirror(path, graph(root))
    initial = memory._state
    api.open_sqlite_storage = lambda *a, **k: memory

async def run():
    try:
        async with await api.open_durable_product_session(path, workspace=root):
            assert expected == "open"
    except api.DurableProductError as exc:
        assert expected == exc.code, (expected, exc.code)
        if backend == "memory":
            assert memory._state is initial
asyncio.run(run())
"""


def test_pre_marker_product_accepts_unmarked_and_refuses_marked_without_writes(
    tmp_path,
):
    source = tmp_path / "de13d"
    archived_git_source(
        source,
        "b42edf6f5486c478bbcc0d5096223886b8ebf6b4",
        "a11b3a147aec98b715a07a28030a798c9d1d470a",
        (
            "src",
            "tests/durable/c2_historical_join_support.py",
            "tests/durable/historical_evidence_support.py",
        ),
    )
    _, task = asyncio.run(held(tmp_path, "keyed-receipt"))

    async def mark():
        async with await opened(tmp_path) as product:
            assert (
                await product.verify_blocked(task, nonce=NONCE)
            ).decision == "receipt"

    for expected in ("open", "incompatible"):
        if expected == "incompatible":
            asyncio.run(mark())
        before = graph(tmp_path)
        for backend in ("memory", "sqlite"):
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-c",
                    OLD_OPEN,
                    str(source),
                    str(tmp_path),
                    backend,
                    expected,
                ],
                cwd=Path(source),
                env=minimal_env(tmp_path),
                check=True,
                timeout=30,
            )
        assert graph(tmp_path) == before
