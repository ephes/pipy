"""The durable terminal's editor while a run executes (DE44s).

The ordinary TUI's mid-turn editor (``TerminalUi.wait_for_active_turn_interrupt``
with ``accept_queue``) keeps steering and follow-up messages in the editor's
own queue until its loop drains them. A durable session's queue is its
store's: Enter and Alt+Enter hand the typed text to ``on_input`` at once (the
durable terminal admits it through the product's busy controls), Alt+Up asks
``on_input`` to restore the queue, and nothing is queued here. The keys and
editing are the ordinary mid-turn editor's (Pi: Enter steers, Alt+Enter
queues a follow-up, Alt+Up dequeues, Escape aborts).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pipy_harness.native.tui import TURN_ABORTED, TURN_SETTLED, TerminalUi
from pipy_harness.native.ui.components.input_editor import (
    EditingAction,
    EditingKeyContext,
    EditingMode,
    apply_editing_key,
    submitted_text_is_local_command,
)

# What ``on_input`` gets: the action and the text it carries.
OnInput = Callable[[EditingAction, str], None]
POLL_SECONDS = 0.05
_QUEUEING = (EditingAction.STEER, EditingAction.FOLLOW_UP)


def watch_busy_input(ui: TerminalUi, done: Any, abort: Any, on_input: OnInput) -> str:
    """Edit while ``done`` is unset; :data:`TURN_SETTLED` when it is set,
    :data:`TURN_ABORTED` on Escape (``abort`` set). Ctrl+C sets ``abort``
    and raises ``KeyboardInterrupt``. Enter (steer), Alt+Enter (follow-up),
    Alt+Up (restore) and a submitted ``/`` or ``!`` line go to ``on_input``."""

    components = ui.components
    driver, screen = components.driver, components.screen
    editor, autocomplete = components.input_editor, components.autocomplete
    context = EditingKeyContext(
        mode=EditingMode.ACTIVE_QUEUE,
        slash_menu_open=lambda: autocomplete.slash_menu_open,
        slash_menu_has_matches=lambda: bool(autocomplete.filtered_commands()),
        slash_menu_exact_match=lambda text: text in autocomplete.filtered_commands(),
        autocomplete_open=lambda: autocomplete.autocomplete_open,
        navigate_slash_menu=autocomplete.navigate_slash_menu,
        navigate_autocomplete=autocomplete.navigate,
        accept_slash_menu=autocomplete.accept_slash_menu_selection,
        accept_autocomplete=autocomplete.accept_selection,
        dismiss_slash_menu=autocomplete.dismiss_slash_menu,
        close_autocomplete=autocomplete.close,
        attempt_path_completion=autocomplete.attempt_path_completion,
        consume_paste=editor.consume_paste,
        insert_paste=components.clipboard_images.insert_paste,
        repaint=screen.paint,
        is_local_command=submitted_text_is_local_command,
        allow_history=False,
        allow_path_completion=True,
        tab_repaint="always",
    )
    fd = ui.input_stream.fileno()
    handed = {
        EditingAction.STEER,
        EditingAction.FOLLOW_UP,
        EditingAction.RESTORE_PENDING,
        EditingAction.LOCAL_COMMAND,
    }
    try:
        with driver.raw_mode():
            while not done.is_set():
                screen.poll_resize_repaint()
                key = screen.read_driver_key(
                    driver.read_key_if_available(fd, POLL_SECONDS)
                )
                if key is None:
                    continue
                outcome = apply_editing_key(editor, key, context)
                if outcome.action is EditingAction.ABORT:
                    abort.set()
                    return TURN_ABORTED
                if outcome.action is EditingAction.INTERRUPT:
                    abort.set()
                    raise KeyboardInterrupt
                if outcome.action in handed:
                    action, text = outcome.action, outcome.text or ""
                    # A submission consumes a restored draft's staged copy;
                    # a restore merges into the draft as it is now.
                    editor.pending_initial_text = (
                        editor.text or None
                        if action is EditingAction.RESTORE_PENDING
                        else None
                    )
                    if action in _QUEUEING and submitted_text_is_local_command(text):
                        # Alt+Enter on a ``/`` or ``!`` line: a command, as Enter.
                        action = EditingAction.LOCAL_COMMAND
                    on_input(action, text)
                    screen.paint()
        return TURN_SETTLED
    finally:
        # The draft typed meanwhile stays in the editor the next line opens.
        editor.pending_initial_text = editor.text or None


__all__ = ["OnInput", "watch_busy_input"]
