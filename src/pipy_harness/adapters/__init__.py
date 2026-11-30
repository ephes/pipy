"""Harness adapter implementations."""

# Importing the adapter protocol in a child process does not need the REPL.
__lazy_modules__ = ("pipy_harness.adapters.native",)

from pipy_harness.adapters.native import (
    CodingSessionAdapter,
    PipyNativeAdapter,
)
from pipy_harness.adapters.subprocess import SubprocessAdapter

__all__ = [
    "PipyNativeAdapter",
    "CodingSessionAdapter",
    "SubprocessAdapter",
]
