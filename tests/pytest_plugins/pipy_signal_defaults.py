"""Let the tests' child processes be interrupted, however pytest started.

A shell without job control starts ``pytest &`` with SIGINT ignored. Child
processes inherit an ignored signal, and Python then installs no
``KeyboardInterrupt`` handler, so a test that interrupts its child waited in
vain until its time limit ran out.

This plugin, loaded through ``addopts`` in ``pyproject.toml``, replaces an
ignored SIGINT by Python's usual handler. An ``exec`` resets a handler to the
default action, so children start as they do from a terminal. Ctrl-C at the
calling script therefore ends such a run too. SIGQUIT and SIGHUP stay as the
caller set them, so a run under ``nohup`` and its workers survive a hangup. The
tests that send SIGHUP to a child fail in such a run, as they always did.
"""

from __future__ import annotations

import signal

if signal.getsignal(signal.SIGINT) is signal.SIG_IGN:
    signal.signal(signal.SIGINT, signal.default_int_handler)
