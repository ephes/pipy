"""Tests for the signal plugin (tests/pytest_plugins)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

PLUGINS = Path(__file__).parent / "pytest_plugins"

# Prints the process's handlers, loads the plugin and does the same in a child.
CODE = """
import signal, subprocess, sys
def show():
    print([signal.Handlers(h).name if isinstance(h, int) else h.__name__
           for h in map(signal.getsignal, (signal.SIGINT, signal.SIGQUIT, signal.SIGHUP))],
          flush=True)
show()
if len(sys.argv) > 1:
    import pipy_signal_defaults
    show()
    subprocess.run([sys.executable, "-c", sys.argv[1]], check=True)
"""


def test_a_child_can_be_interrupted_when_the_run_ignores_sigint() -> None:
    """``pytest &`` in a script under ``nohup``: SIGINT works again, and what
    the caller asked for on a hangup holds for the run and its workers."""
    ignoring = "trap '' INT QUIT HUP; exec \"$@\""
    result = subprocess.run(
        ["/bin/sh", "-c", ignoring, "sh", sys.executable, "-c", CODE, CODE],
        env={**os.environ, "PYTHONPATH": str(PLUGINS)},
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    usual = "['default_int_handler', 'SIG_IGN', 'SIG_IGN']"
    assert result.stdout.splitlines() == [
        "['SIG_IGN', 'SIG_IGN', 'SIG_IGN']",
        usual,
        usual,
    ]
