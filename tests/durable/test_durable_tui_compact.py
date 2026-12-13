"""DE29h: ``/compact`` in the durable TUI.

The editor line ``/compact [instructions]`` reaches the product's
``compact()`` instead of the model or the "commands unavailable" notice;
the outcome becomes one notice (or an error line). Other commands keep
their notice.
"""

from __future__ import annotations

from typing import Any

import pytest

from pipy_harness import durable_tui
from pipy_harness.durable_tui import (
    compact_instructions,
    compaction_notice,
)
from pipy_harness.product_durable import OrdinaryInput
from pipy_harness.sdk import DurableCompaction


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("/compact", ""),
        ("  /compact  ", ""),
        ("/compact keep the plan ", "keep the plan"),
        ("/compactly", None),
        ("/compacts x", None),
        ("compact", None),
        ("/quit", None),
    ],
)
def test_compact_instructions(line: str, expected: str | None) -> None:
    assert compact_instructions(line) == expected


def test_compaction_notice() -> None:
    assert compaction_notice(DurableCompaction(7, "completed", None, 9)) == (
        "Compacted: earlier history is summarized for the next request.",
        False,
    )
    assert compaction_notice(DurableCompaction(7, "completed")) == (
        "Nothing to compact.",
        False,
    )
    failed = DurableCompaction(
        7, "failed", reason="model_error", error="Summarization failed: boom"
    )
    assert compaction_notice(failed) == ("Error: Summarization failed: boom", True)
    orphaned = DurableCompaction(7, "orphaned", reason="task_too_old")
    assert compaction_notice(orphaned) == (
        "Error: compaction orphaned (task_too_old)",
        True,
    )


class _Ui:
    def __init__(self, *lines: str) -> None:
        self.lines = [f"{line}\n" for line in lines]

    def read_line(self, _prompt: str) -> str:
        return self.lines.pop(0) if self.lines else ""


class _Session:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def take_later(self) -> None:
        # DE44s: no line was typed during a run.
        return None

    def compact(self, instructions: str | None) -> None:
        self.calls.append(("compact", instructions))

    def prompt(self, text: str, mark: int | None = None) -> None:
        self.calls.append(("prompt", text))

    def notice(self, text: str) -> None:
        self.calls.append(("notice", text))

    def hotkey(self, marker: str) -> None:
        self.calls.append(("hotkey", marker))

    def command_line(self, text: str, mark: int | None = None) -> None:
        # DE44m: other ``/`` and ``!`` lines go to the session, which runs a
        # skill or template and otherwise shows COMMANDS_UNAVAILABLE.
        self.calls.append(("command_line", text))


def test_prompts_route_compact_and_keep_other_commands_refused() -> None:
    session = _Session()
    ui = _Ui("/compact", "/compact keep it", "/settings", "!ls", "hello", "/quit", "x")
    durable_tui._prompts(ui, session)  # type: ignore[arg-type]
    assert session.calls == [
        ("compact", None),
        ("compact", "keep it"),
        ("command_line", "/settings"),
        ("command_line", "!ls"),
        ("prompt", "hello"),
    ]


def test_turn_refuses_beside_an_active_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """DE43c3: SDK ``submit`` queues on an active run by default; the TUI
    drives its own runs and refuses ``busy`` instead of queueing unseen."""
    import asyncio

    from pipy_harness.sdk import DurableProductError

    calls: list[tuple[str, dict[str, Any]]] = []

    class _Product:
        async def submit(self, text: str, **options: Any) -> None:
            calls.append((text, options))
            if options.get("when_busy") == "reject":
                raise DurableProductError("busy")

        async def resume(self) -> None:
            raise AssertionError("no run is resumed for a refused prompt")

    async def settled(_feed: Any) -> None:
        return None

    monkeypatch.setattr(durable_tui, "_settle_view", settled)
    session = object.__new__(durable_tui.DurableTerminalSession)
    session._product = _Product()  # type: ignore[assignment]
    session._feed = object()  # type: ignore[assignment]
    with pytest.raises(DurableProductError, match="busy"):
        asyncio.run(session._turn(OrdinaryInput("hello")))
    assert calls == [
        ("hello", {"when_busy": "reject", "provider_text": None, "held_mark": None})
    ]
