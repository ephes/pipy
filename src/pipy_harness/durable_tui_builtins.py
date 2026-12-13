"""``/copy``, ``/session``, ``/hotkeys``, ``/changelog``, ``/thinking`` and
``/scoped-models`` of the ordinary durable terminal and its line mode
(DE44zm).

The ordinary editor and line REPL run these through
``ProviderConfigurationCommandEffects`` and the session commands' ``/session``
(``native/repl``). The durable terminal runs the same text and actions over
its own state:

* ``/hotkeys`` renders the ordinary keybindings (``keybindings.json``
  overrides included); the editor is given the same manager, so the keys it
  reads are the ones shown. ``/changelog`` renders the shipped changelog.
* ``/copy`` copies the last assistant answer of the store's committed
  projection (a migrated store's imported branch first) through the
  ordinary clipboard path.
* ``/session`` is the ordinary ``Session Info`` block over the store: its
  file (``In-memory`` on Memory), the ordinary route's session ID, its
  name, the counts and the usage of its stored messages, the cost by
  model and the re-billed cache, a context reset at each of the store's
  compactions.
* ``/thinking`` and ``/scoped-models`` act on the DE44zk provider state;
  a level change is the durable level switch (``configure``: one commit,
  effective at the next run, stored with the store), ``/scoped-models
  next``/``prev`` the DE44zk model cycle (Ctrl+P), and the scope patterns
  are the ordinary settings' ``enabledModels``.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

from pipy_harness.native.clipboard import copy_to_clipboard
from pipy_harness.native.durable.completed_projection import ProjectionClosed
from pipy_harness.native.session_tree import CompactionEntry, MessageEntry
from pipy_harness.sdk import DurableProductError, DurableProductSession

if TYPE_CHECKING:
    from pipy_harness.durable_tui import DurableTerminalSession
    from pipy_harness.durable_tui_models import Configuration
    from pipy_harness.native.keybindings import KeybindingsManager
    from pipy_harness.native.session_tree import NativeSessionTree, SessionEntry

# The ordinary built-ins without an argument (``BuiltinArgumentContract.NONE``:
# only the exact literal is the command).
EXACT = frozenset({"/copy", "/session", "/hotkeys", "/changelog"})
# With an optional argument (``OPTIONAL_ARG``, ``USAGE_AWARE``).
ARGUMENTS = frozenset({"/thinking", "/scoped-models"})
COMPACTION_KIND = "pi.compaction"


def session_entries(
    imported: Sequence[object],
    messages: Sequence[tuple[int, object]],
    *,
    compactions: Sequence[int],
) -> list[SessionEntry]:
    """The ordinary session entries ``/session`` reads: the imported
    branch, then each committed message (``(entry ID, message)``), a
    compaction placed before the first message committed after it."""
    entries: list[SessionEntry] = []

    def message(value: object) -> None:
        entries.append(MessageEntry(str(len(entries)), None, "", cast(Any, value)))

    for value in imported:
        message(value)
    pending = sorted(compactions)
    for entry_id, value in messages:
        while pending and pending[0] < entry_id:
            pending.pop(0)
            entries.append(CompactionEntry(str(len(entries)), None, "", "", "", 0))
        message(value)
    return entries


class Builtins:
    """The DE44zm commands of one durable terminal session; runs on the
    main thread between runs, product reads go through the loop thread."""

    def __init__(self, session: DurableTerminalSession) -> None:
        self._session = session
        self._keys: KeybindingsManager | None = None

    def adopt(self, keys: KeybindingsManager) -> None:
        """The editor's keybindings (the ordinary ones the terminal was
        built with), which ``/hotkeys`` shows."""
        self._keys = keys

    def keybindings(self) -> KeybindingsManager:
        """The ordinary keybindings (``KeybindingsManager.create``), loaded
        once for the session as the ordinary composition loads them."""
        from pipy_harness.native.keybindings import KeybindingsManager

        if self._keys is None:
            self._keys = KeybindingsManager.create()
        return self._keys

    def line(self, text: str) -> bool:
        """Run ``text`` if it is one of these commands on the ordinary route;
        whether it was."""
        configuration = self._configuration()
        if configuration is None:
            return False
        stripped = text.strip()
        command, _, argument = stripped.partition(" ")
        if stripped in EXACT:
            {
                "/copy": self._copy,
                "/session": self._info,
                "/hotkeys": self._hotkeys,
                "/changelog": self._changelog,
            }[stripped]()
            return True
        if command not in ARGUMENTS:
            return False
        if command == "/thinking":
            self._thinking(configuration, argument.strip())
        else:
            self._scoped(configuration, argument.strip())
        return True

    def _configuration(self) -> Configuration | None:
        return self._session._configuration

    def _notice(self, text: str) -> None:
        """A notice in the editor; in line mode a line on stderr, sanitized
        as the ordinary line REPL's ``emit_diagnostic`` sanitizes it (stored
        names, settings and keybinding values never reach the terminal as
        control sequences)."""
        if self._session._editor() is None:
            from pipy_harness.native.session_tree_commands import (
                sanitize_label_text,
            )

            text = "\n".join(sanitize_label_text(line) for line in text.splitlines())
        self._session.notice(text)

    def _error(self, configuration: Configuration, message: str) -> None:
        """Pi ``showError``: ``Error: ...`` in the editor, the sanitized
        notice in line mode."""
        if self._session._editor() is None:
            self._notice(message)
        else:
            configuration._error(message)

    # -- /hotkeys and /changelog ----------------------------------------------

    def _hotkeys(self) -> None:
        from pipy_harness.native.keybindings import render_hotkeys

        self._notice(render_hotkeys(self.keybindings()))

    def _changelog(self) -> None:
        from pipy_harness.native.changelog import (
            read_changelog_entries,
            render_changelog,
        )

        self._notice(render_changelog(read_changelog_entries()))

    # -- the store's committed view -------------------------------------------

    def _read(self, work: Any) -> Any:
        """``work`` on the loop thread over the settled view; ``None`` when
        the store refused or the view cannot be read (said)."""
        from pipy_harness.durable_tui import VIEW_REFUSED

        session = self._session
        feed = session._feed
        if feed is not None and feed.unsupported:
            # Rows the view cannot show are rows these commands cannot read.
            self._notice(VIEW_REFUSED)
            return None
        try:
            return session._worker.schedule(work).result()
        except DurableProductError as error:
            session._refused(error, startup=False)
        except ProjectionClosed as closed:
            session._stopped_view(closed)
        return None

    async def _messages(self) -> tuple[tuple[object, ...], list[tuple[int, object]]]:
        """The imported branch and the committed messages, each with its
        entry ID, after every committed fact was painted."""
        from pipy_harness.durable_tui import _settle_view

        session = self._session
        product, feed = session._product, session._feed
        assert product is not None and feed is not None
        snapshot = await _settle_view(feed)
        imported = await product.imported_history()
        return imported, [
            (message.entry_id, message.decode())
            for message in snapshot.messages
            # A custom message a run took as its input is the ordinary
            # tree's custom message entry, not a message entry (DE44zg).
            if message.custom is None
        ]

    # -- /copy ----------------------------------------------------------------

    def _copy(self) -> None:
        from pipy_harness.native.repl.provider_config_commands import (
            copy_last_answer,
        )

        shown: list[object] = []
        if self._session._product is not None:
            read = self._read(self._messages)
            if read is None:
                return
            imported, messages = read
            shown = [*imported, *(value for _, value in messages)]
        self._notice(
            copy_last_answer(
                cast(Any, shown),
                error_stream=sys.stderr,
                clipboard_copy=copy_to_clipboard,
            )
        )

    # -- /session -------------------------------------------------------------

    def _info(self) -> None:
        session = self._session
        if session._not_started():
            return
        text = self._read(self._session_info)
        if text is not None:
            self._notice(text)

    async def _session_info(self) -> str:
        from pipy_harness.native.repl.turn_leaves import pricing_for

        configuration = self._configuration()
        product = self._session._product
        assert product is not None and configuration is not None
        _imported, messages = await self._messages()
        state = configuration._models.state

        def rate(provider: str, model: str) -> float:
            pricing = pricing_for(state, provider, model)
            return 0.0 if pricing is None else pricing.cache_read_per_million

        return await session_text(product, messages, rate)

    # -- /thinking ------------------------------------------------------------

    def _thinking(self, configuration: Configuration, argument: str) -> None:
        """Pi ``/thinking``: a level of the model's levels for the session,
        else the selector (its save key also saves ``defaultThinkingLevel``);
        in line mode a bare one prints the level."""
        from pipy_harness.native.thinking import DEFAULT_THINKING_LEVEL
        from pipy_harness.native.ui.components.search_selectors import (
            ThinkingSearchSelector,
        )

        state = configuration._models.state
        levels = state.current_thinking_levels()
        if argument:
            normalized = argument.lower()
            level = next((c for c in levels if c.lower() == normalized), None)
            if level is None:
                self._error(
                    configuration,
                    f'pipy: Unknown thinking level "{argument}". '
                    f"Available levels: {', '.join(levels)}.",
                )
                return
            self._select_level(configuration, level, persist=False)
            return
        current = state.current_thinking_level()
        ui = self._session._editor()
        if ui is None:
            self._notice(
                f"pipy: thinking level: {current or 'off'} "
                f"(available: {', '.join(levels)})"
            )
            return
        settings = configuration._models.settings
        selector = ThinkingSearchSelector(
            levels=levels,
            current=current or "off",
            default=settings.get_default_thinking_level() or DEFAULT_THINKING_LEVEL,
            keys=ui.components.modals.selector_keys("app.thinking.save"),
        )
        closed = ui.components.modals.run_search_selector(selector)
        if isinstance(closed.value, str):
            self._select_level(configuration, closed.value, persist=closed.save)

    def _select_level(
        self, configuration: Configuration, level: str, *, persist: bool
    ) -> None:
        """Pi ``selectThinkingLevel``: the durable level for the session,
        then the saved default."""
        failed = self._set_level(configuration, level)
        if failed is not None:
            self._error(configuration, f"pipy: thinking level unchanged ({failed}).")
            return
        if not persist:
            self._notice(f"Thinking level: {level}")
            return
        try:
            configuration._models.settings.set_value("defaultThinkingLevel", level)
        except RuntimeError as exc:
            self._notice(
                f"pipy: thinking level: {level} (could not save default: {exc})"
            )
            return
        self._notice(f"Default thinking level: {level}")

    def _set_level(self, configuration: Configuration, level: str) -> str | None:
        """The level switch of RPC ``set_thinking_level`` (DE44zk's gate
        first); the reason it was refused, else ``None``."""
        refused = configuration._read_only()
        if refused is not None:
            return refused.removeprefix("pipy: ")
        try:
            taken = configuration._call(lambda: self._level(configuration, level))
        except DurableProductError as error:
            return error.code
        if not taken:
            return "unsupported thinking level"
        configuration._models.state.assign_thinking_level(level)
        return None

    async def _level(self, configuration: Configuration, level: str) -> bool:
        from pipy_harness.native.thinking import clamp_thinking_level

        thinking, spec = await configuration._current()
        if spec is not None and clamp_thinking_level(spec, level) != level:
            return False
        if level == thinking:
            return True  # as the ordinary one, a no-op level writes nothing
        product = self._session._product
        if product is None:
            # Before the store exists: the level its first prompt opens with.
            configuration._models.thinking = level
        else:
            await product.configure(thinking=level)
        return True

    # -- /scoped-models -------------------------------------------------------

    def _scoped(self, configuration: Configuration, argument: str) -> None:
        """The ordinary ``/scoped-models``: the overlay (editor) or the
        patterns and the cycle set (line mode), ``clear``, ``next``/``prev``
        (the model cycle of Ctrl+P), or new patterns."""
        from pipy_harness.native.repl.selector_actions import (
            open_scoped_models_overlay,
        )
        from pipy_harness.native.scoped_models import (
            filter_scoped_references,
            next_reference,
        )

        state = configuration._models.state
        settings = configuration._models.settings
        available = [
            option.selection.reference
            for option in state.model_options()
            if option.available
        ]
        patterns = settings.get_enabled_models()
        ui = self._session._editor()
        if not argument and ui is not None and available:
            open_scoped_models_overlay(ui, state=state, settings=settings)
        elif not argument:
            scoped = filter_scoped_references(available, patterns)
            self._notice("pipy: scoped models:")
            self._notice(
                "  patterns: "
                + (", ".join(patterns) if patterns else "(none — full catalog)")
            )
            self._notice(
                "  cycle set: " + (", ".join(scoped) if scoped else "(none available)")
            )
        elif argument in {"next", "prev"}:
            # DE44zk's model cycle (Ctrl+P), its message sanitized here.
            scoped = filter_scoped_references(available, patterns)
            target = next_reference(
                scoped, state.current_selection().reference, forward=argument == "next"
            )
            if target is None:
                self._notice("pipy: no models available to cycle.")
            else:
                self._notice(configuration.switch(target, persist=True)[1])
        else:
            chosen = [] if argument == "clear" else argument.split()
            try:
                settings.set_enabled_models(chosen)
                message = (
                    "pipy: scoped models set: " + ", ".join(chosen)
                    if chosen
                    else "pipy: scoped models cleared (cycle uses the full catalog)."
                )
            except RuntimeError as exc:
                message = f"pipy: could not update scoped models: {exc}"
            self._notice(message)


async def session_text(
    product: DurableProductSession,
    messages: Sequence[tuple[int, object]],
    rate: Callable[[str, str], float],
) -> str:
    """The ordinary ``/session`` block over ``product``'s store, its
    committed ``messages`` (entry ID, message) after what it imported: a
    migrated store's staged native tree as the ordinary ``/session`` reads
    that file (every entry and branch, its name), a child's copied rows."""
    from pipy_harness.native.session_usage import format_session_info
    from pipy_harness.ordinary_session_transition import target

    configured = await product.configuration()

    def read() -> tuple[Any, Any, list[int], Any]:
        header = product._header()
        storage = product._session._owner.storage
        return (
            header,
            target(product),
            _compactions(storage, header["conversation"]),
            _native_tree(storage, header),
        )

    header, identity, compactions, native = await product._read(read)
    name = header.get("session_name") or None
    own = session_entries((), messages, compactions=compactions)
    if native is not None:
        entries = [*native.get_entries(), *own]
        name = name or native.name
    elif "parent_session" in header:
        # A child's copied rows are its history (DE44a2).
        imported = await product.imported_history()
        entries = [*session_entries(imported, (), compactions=()), *own]
    else:
        # A born store, or a migrated one whose staged tree cannot be read:
        # what the store committed (never the flattened model context).
        entries = own
    tree = SimpleNamespace(
        name=name,
        path=identity.session_path,
        session_id=identity.session_id,
        get_entries=lambda: entries,
    )
    return format_session_info(
        cast(Any, tree),
        selected_model=(configured.provider, configured.model),
        cache_read_rate=rate,
    )


def _native_tree(storage: Any, header: Any) -> NativeSessionTree | None:
    """A migrated store's staged native tree (DE41), as the ordinary
    session opens that file; ``None`` for any other store, a child of one
    (its copied rows are its history) and a staged tree that cannot be
    read."""
    from pipy_harness.native.legacy_seed import SeedRefused, _imported_tree

    if "legacy_import" not in header or "parent_session" in header:
        return None
    try:
        return _imported_tree(storage)[1]
    except SeedRefused:
        return None


def _compactions(storage: Any, conversation: int) -> list[int]:
    """The entry IDs of the conversation's compactions (a fork's inherited
    ones included, as its messages are)."""
    from pipy_harness.native.durable.storage import EntryQuery

    found: list[int] = []
    cursor = None
    while True:
        page = storage.scan_entries(
            EntryQuery({"conversationId": conversation}), 128, cursor
        )
        found.extend(
            entry.id
            for entry in page.items
            if entry.to_tree()["kind"] == COMPACTION_KIND
        )
        cursor = page.next
        if cursor is None:
            return found


__all__ = ["Builtins", "session_entries", "session_text"]
