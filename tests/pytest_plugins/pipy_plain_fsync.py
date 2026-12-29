"""Flush test stores with plain ``fsync`` instead of ``F_FULLFSYNC`` on macOS.

The product asks macOS to empty the drive's cache at every durable commit
(``PRAGMA fullfsync`` and ``F_FULLFSYNC``). That only matters when the machine
loses power, which no test can observe: a killed process loses nothing that
reached the operating system, and neither does a reopened store. It costs about
4 ms a call, all test processes of the machine queue for the same drive, and
other file operations wait behind them, so it was the largest single part of a
full run and grew with the load.

This plugin, loaded through ``addopts`` in ``pyproject.toml``, gives the test
process the settings the product has on Linux: ``synchronous=FULL`` with
``fsync``. Child processes keep the product's settings. So does everything
marked ``product_flush``, which the tests of the flush itself are, and a whole
run with ``PIPY_TEST_PRODUCT_FLUSH=1``.
"""

from __future__ import annotations

import fcntl
import os
import sys

import pytest

_SQLITE = "pipy_harness.native.durable.sqlite_connection"
_FULL: int | None = getattr(fcntl, "F_FULLFSYNC", None)
_PRODUCT_ONLY = os.environ.get("PIPY_TEST_PRODUCT_FLUSH", "0") not in ("", "0")


def _use(*, product: bool) -> None:
    if _FULL is None:
        return
    if product:
        setattr(fcntl, "F_FULLFSYNC", _FULL)
    elif hasattr(fcntl, "F_FULLFSYNC"):
        delattr(fcntl, "F_FULLFSYNC")
    # Only when a test already imported it: the plugin loads no product code.
    module = sys.modules.get(_SQLITE)
    if module is not None:
        setattr(module, "_PLATFORM", sys.platform if product else "linux")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "product_flush: flushes to the drive as the product does"
    )


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    marked = item.get_closest_marker("product_flush") is not None
    _use(product=_PRODUCT_ONLY or marked)


def pytest_unconfigure(config: pytest.Config) -> None:
    _use(product=True)
