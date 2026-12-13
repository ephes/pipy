"""``/export``, ``/share``, ``/import`` and ``/reload`` on the ordinary
durable terminal and its line mode (DE44zn).

The ordinary editor runs these through ``TransferCommandEffects`` and
``ReloadCommandEffects`` over its native tree; a durable session has no
native tree, so the commands here build one in memory and hand it to the
ordinary functions (``export_distribution``), which write the same files
and print the same lines:

* *Export.* A migrated store (DE41) exports the tree DE41's reverse
  migration would write (the frozen tree's exact bytes, then one record
  per durable entry after the seed, ``durable-<entry ID>``), when that
  export proves; else, and for every born-durable store, the committed
  projection is the branch: each record ``get_messages`` lists (DE44j),
  in that order, a migrated store's or a fork child's imported branch
  first, a ``ctx.append_entry`` record (DE44zi) and a custom message
  (DE44zf) at their place, the session name last. What the native tree
  holds and a durable store does not (wall-clock times, compaction
  summaries, model and thinking-level changes, labels) and what a durable
  store holds that the native tree cannot (a ``bash`` record of RPC
  ``bash``) are not exported; the slice spec names them.
* *Share* uploads the HTML export's page as the ordinary ``/share`` does.
* *Import* refuses by name (:data:`IMPORT_REFUSED`, reason there).
* *Reload* re-reads the settings, the keybindings, the resources and the
  models, and stores the start composed over them with the store (the
  product's ``configure``: the system prompt and the tool budget, taken by
  the next run); a command typed during a run runs after it (DE44s). The
  extensions and MCP servers stay the ones the route bound at its start
  (:data:`RELOAD_KEPT`).
"""

from __future__ import annotations

import contextlib
import sys
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.coding.commands import CodingCommandAction
from pipy_harness.native.durable.custom_messages import (
    CustomMessageRecord,
    custom_entry_record,
    shown_record,
)
from pipy_harness.native.legacy_export import EXPORT_ID_PREFIX, _native
from pipy_harness.native.session_tree import (
    CustomEntry,
    CustomMessageEntry,
    MessageEntry,
    NativeSessionTree,
    SessionEntry,
    SessionHeader,
    SessionInfoEntry,
    _now_iso,
)

if TYPE_CHECKING:
    from pipy_harness.durable_tui import DurableTerminalSession
    from pipy_harness.native.agent.messages import AgentTranscriptMessage
    from pipy_harness.native.durable.completed_values import CompletedSnapshot
    from pipy_harness.native.durable.storage import Storage
    from pipy_harness.native.export_distribution import ShareResult
    from pipy_harness.product_durable import OrdinaryStart
    from pipy_harness.sdk import DurableProductSession

Tree = dict[str, Any]

IMPORT_REFUSED = (
    "pipy: /import is not available in the durable TUI: an imported JSONL is "
    "a native session, which a durable session can only take through a "
    "migration (stage, validate, activate) that this terminal does not run; "
    "start pipy with PIPY_DURABLE_DEFAULT=0 to import it."
)
RELOAD_KEPT = (
    "pipy: extensions and MCP servers are not reloaded in the durable TUI; "
    "restart pipy to reload them."
)
RELOADED = "pipy: reloaded settings, keybindings, and resources."
# The DE41 fence's refusal (``session_routes.admit_legacy_writer``).
MIGRATED_JSONL = "native session was migrated to a durable store and is read-only"


@dataclass(frozen=True, slots=True)
class Reloaded:
    """What a reload composed (``TerminalBinding.reload``): the start over
    the re-read settings and resources, the resolver of a typed ``/``
    line's resource, and the lines it reported."""

    start: OrdinaryStart | None
    resource: Callable[[str], tuple[str | None, str | None, bool] | None] | None
    lines: tuple[str, ...] = ()


class Transfer:
    """``/export``, ``/share``, ``/import`` and ``/reload`` of one durable
    terminal session. Runs on the main thread between runs (a command typed
    during a run runs after it); product reads go through the session's
    loop thread."""

    def __init__(self, session: DurableTerminalSession) -> None:
        self._session = session
        # The system prompt the store sends, read with the last tree, and
        # whether the store is a migrated one (DE41).
        self._prompt: str | None = None
        self._migrated = False

    def line(self, text: str) -> bool:
        """Run ``text`` if the ordinary classification makes it one of
        these commands; whether it did."""
        from pipy_harness.native.coding.command_registry import (
            classify_coding_command,
        )

        outcome = classify_coding_command(ProductContent(text))
        action = outcome.action
        if action is CodingCommandAction.SESSION_EXPORT:
            self._export(outcome.argument)
        elif action is CodingCommandAction.SESSION_SHARE:
            self._share()
        elif action is CodingCommandAction.SESSION_IMPORT:
            self._notice(IMPORT_REFUSED)
        elif action is CodingCommandAction.RELOAD:
            self._reload()
        else:
            return False
        return True

    # -- export and share -------------------------------------------------------

    def _notice(self, text: str) -> None:
        self._session.notice(text)

    def _system_prompt(self) -> str:
        """The prompt the exported page shows: the store's own (read with
        the tree), else the start's before the store exists."""
        if self._prompt is not None:
            return self._prompt
        start = self._session._binding.start
        return "" if start is None else start.system_prompt

    def _tree(self) -> NativeSessionTree:
        """The session as a native tree (an empty one before the store
        exists: the ordinary messages say there is nothing yet)."""
        session = self._session
        product = session._product
        binding = session._binding
        self._prompt, self._migrated = None, False
        if product is None:
            return NativeSessionTree(
                header=SessionHeader("", _now_iso(), str(binding.workspace)),
                path=binding.store,
                persist=False,
            )
        feed = session._feed
        assert feed is not None

        async def read() -> Exported:
            from pipy_harness.durable_tui import _settle_view

            snapshot = await _settle_view(feed)
            return await native_tree(product, snapshot, binding.store)

        exported = session._worker.schedule(read).result()
        self._prompt, self._migrated = exported.prompt, exported.migrated
        return exported.tree

    def _export(self, argument: ProductContent | None) -> None:
        from pipy_harness.native.repl.session_transfer import export_session

        output = self._destination(argument)
        if output is not None and self._backing(output):
            self._notice("pipy: Export destination identifies the backing session.")
            return
        tree = self._read_tree()
        if tree is None:
            return
        if self._migrated and output is not None and output.suffix.lower() == ".jsonl":
            # The DE41 fence (``admit_legacy_writer``): no native file with
            # the migrated identity while the store holds it, checked here
            # on the store, not on the redacted ID the file would carry.
            self._notice(f"pipy: {MIGRATED_JSONL}")
            return
        export_session(
            argument,
            session_tree=tree,
            cwd=self._session._workspace,
            system_prompt=self._system_prompt(),
            diagnostic=self._notice,
            tool_renderers=self._renderers(),
        )

    def _destination(self, argument: ProductContent | None) -> Path | None:
        """The path a named export writes (as ``export_session`` reads
        it), ``None`` for the default page."""
        from pipy_harness.native.export_distribution import (
            parse_command_path_argument,
        )

        named = (
            None if argument is None else parse_command_path_argument(argument.value)
        )
        if not named:
            return None
        output = Path(named).expanduser()
        return output if output.is_absolute() else self._session._workspace / output

    def _backing(self, output: Path) -> bool:
        """Whether ``output`` is the store or one of its SQLite and
        ownership sidecars (the ordinary export refuses the backing session
        file itself; a store has more files to protect): a name of one of
        them in the store's directory (the directory by file identity, the
        name compared normalized and case-folded, as a case- and
        normalization-insensitive file system compares it, existing or
        not), or an existing file that is one of them."""
        from pipy_harness.native.durable.ownership import (
            GUARD_SUFFIX,
            LOCK_SUFFIX,
            SIDECARS,
        )

        store = self._session._binding.store
        if store is None:
            return False
        # The path the writer reaches: links followed, ``..`` after a
        # directory it would create taken as it takes it.
        output = output.resolve()
        suffixes = ("", LOCK_SUFFIX, GUARD_SUFFIX, *SIDECARS)
        if _folded(output.name) in {_folded(f"{store.name}{s}") for s in suffixes}:
            with contextlib.suppress(OSError):
                if output.parent.samefile(store.parent):
                    return True
        for suffix in suffixes:
            with contextlib.suppress(OSError):
                if output.samefile(Path(f"{store}{suffix}")):
                    return True
        return False

    def _read_tree(self) -> NativeSessionTree | None:
        from pipy_harness.durable_tui import VIEW_STOPPED
        from pipy_harness.native.durable.completed_projection import (
            ProjectionClosed,
        )
        from pipy_harness.sdk import DurableProductError

        session = self._session
        if session._product is not None and session._feed is None:
            self._notice(VIEW_STOPPED)
            return None
        try:
            return self._tree()
        except DurableProductError as error:
            self._notice(f"pipy: durable session refused ({error.code}).")
        except ProjectionClosed as closed:
            session._stopped_view(closed)
        return None

    def _renderers(self) -> Callable[[], Any] | None:
        renderers = self._session._binding.renderers
        return None if renderers is None else (lambda: renderers)

    def _share(self) -> None:
        """The ordinary ``/share`` (``TransferCommandEffects._execute_share``):
        the HTML export's page as a secret gist; Escape cancels the upload
        in the editor."""
        from pipy_harness.native.export_distribution import (
            NativeExportError,
            resolve_github_token,
        )
        from pipy_harness.native.repl.session_transfer import (
            share_native_session_command,
        )

        token = resolve_github_token()
        if not token:
            self._notice(
                "pipy: No GitHub token found. Set GITHUB_TOKEN or run `gh auth login`."
            )
            return
        tree = self._read_tree()
        if tree is None:
            return
        try:
            result = share_native_session_command(
                session_tree=tree,
                token=token,
                abort_event=None,
                terminal_ui=self._session._editor(),
                error_stream=sys.stderr,
                system_prompt=self._system_prompt(),
                tool_renderers=self._renderers(),
            )
        except NativeExportError as exc:
            self._notice(f"pipy: {exc}")
            return
        self._shared(result)

    def _shared(self, result: ShareResult | None) -> None:
        if result is None:
            return
        if result.viewer_url:
            self._notice(
                f"pipy: share URL: {result.viewer_url}\n"
                f"pipy: gist URL: {result.gist_url}"
            )
        else:
            self._notice(f"pipy: gist URL: {result.gist_url}")

    # -- reload -----------------------------------------------------------------

    def _reload(self) -> None:
        """Re-read what the route composes from files and store the start
        composed over it; the extensions and MCP servers are kept."""
        session = self._session
        binding = session._binding
        reload = binding.reload
        if reload is None:
            return
        ui = session._editor()
        if ui is not None and ui.keybindings_manager is not None:
            ui.keybindings_manager.reload()
        product = session._product
        # The start over the session's current model (a ``/model`` switch
        # included), as the ordinary reload composes over the live one.
        reloaded = reload(None if product is None else product._profile)
        for line in reloaded.lines:
            self._notice(line)
        start = reloaded.start
        session._binding = replace(
            binding,
            start=start if start is not None else binding.start,
            resource=reloaded.resource,
        )
        if start is not None and product is not None and not session.read_only:
            from pipy_harness.sdk import DurableProductError

            try:
                session._worker.schedule(
                    lambda: product.configure(
                        system_prompt=start.system_prompt,
                        tool_budget=start.tool_budget,
                    )
                ).result()
            except DurableProductError as error:
                self._notice(
                    f"pipy: durable session refused ({error.code}); the "
                    "reloaded start applies when pipy starts again."
                )
        self._notice(RELOADED)
        self._notice(RELOAD_KEPT)


def _folded(name: str) -> str:
    """``name`` as a case- and normalization-insensitive file system
    compares it."""
    return unicodedata.normalize("NFD", name).casefold()


class Exported(NamedTuple):
    """A session as a native tree, the system prompt its store sends and
    whether the store is a migrated one."""

    tree: NativeSessionTree
    prompt: str
    migrated: bool


async def native_tree(
    product: DurableProductSession, snapshot: CompletedSnapshot, store: Path | None
) -> Exported:
    """The bound session as a native tree backed by ``store`` (never
    written): DE41's reverse export of a migrated store when it proves,
    else the committed projection ``snapshot`` with the imported branch;
    with the system prompt the store's next run sends (a start pending on
    an unseeded import included)."""
    from pipy_harness.durable_product_api import _unseeded
    from pipy_harness.durable_rpc_tree import imported_ids
    from pipy_harness.native.agent.request import AgentProviderRequestSnapshot
    from pipy_harness.native.durable.canonical_codec import decode_canonical

    imported = await product.imported_history()

    def read() -> tuple[Tree, bytes | None, list[str], str]:
        storage = product._session._owner.storage
        value = product._header()
        ids = imported_ids(storage, value, product._conversation_id, len(imported))
        # A start waits for the seed only while the import is unseeded.
        pending = product._seeding_start if _unseeded(value) else None
        template = decode_canonical(value["template"])
        assert isinstance(template, AgentProviderRequestSnapshot)
        prompt = (
            pending[0]
            if pending is not None and pending[0] is not None
            else template.request.system_prompt
        )
        return value, reversed_tree(storage, value), ids, prompt

    value, raw, ids, prompt = await product._read(read)
    if raw is not None:
        from pipy_harness.native.session_tree import _decode_file_entries_strict

        header, entries = _decode_file_entries_strict(raw.decode("utf-8"))
        tree = NativeSessionTree(header=header, path=store, persist=False)
        tree._load_entries(entries)
        return Exported(tree, prompt, True)
    stamp = _now_iso()
    parent = value.get("parent_session")
    # A migrated store keeps the native session's identity (DE41).
    identity = value.get("session_id") or value.get("legacy_import")
    header = SessionHeader(
        str(identity or snapshot.conversation_id),
        stamp,
        str(product._workspace),
        parent_session=parent if type(parent) is str else None,
    )
    tree = NativeSessionTree(header=header, path=store, persist=False)
    name = value.get("session_name")
    tree._load_entries(
        projected_entries(
            zip(ids, imported, strict=True),
            snapshot,
            stamp,
            name if type(name) is str and name else None,
        )
    )
    return Exported(tree, prompt, "legacy_import" in value)


def reversed_tree(storage: Storage, value: Tree) -> bytes | None:
    """A migrated store's tree as DE41's reverse migration would write it:
    the frozen tree's bytes, then the store's writes after its seed
    (``legacy_export.export_store``, proven); ``None`` for another store and
    when that export refuses."""
    from pipy_harness.native.durable.storage import EntryQuery
    from pipy_harness.native.legacy_export import (
        ExportRefused,
        export_store,
        frozen_history,
    )

    if "legacy_import" not in value:
        return None
    try:
        frozen = frozen_history(storage)
        if value.get("legacy_seed") is None:
            # Nothing seeded: the tree as imported, when nothing was written.
            query = EntryQuery({"conversationId": value["conversation"]})
            return None if storage.scan_entries(query, 1).items else frozen
        return export_store(storage, value, frozen).raw
    except ExportRefused:
        return None


def projected_entries(
    imported: Iterable[tuple[str, AgentTranscriptMessage]],
    snapshot: CompletedSnapshot,
    stamp: str,
    name: str | None = None,
) -> list[SessionEntry]:
    """The listed records as native entries, one linear branch: the
    imported branch (``imported-<n>``, or a fork child's entry IDs), then
    each committed record under ``durable-<entry ID>`` (a later record of
    one entry ``durable-<entry ID>:<n>``), every one stamped ``stamp``;
    ``name`` as a final ``session_info`` entry. A ``bash`` record (RPC
    ``bash``) has no native form and is left out."""
    keyed: list[tuple[str, Record]] = [
        (key if not key.isdecimal() else f"{EXPORT_ID_PREFIX}{key}", message)
        for key, message in imported
    ]
    keyed.extend(
        (f"{EXPORT_ID_PREFIX}{entry_id}", record)
        for entry_id, record in _records(snapshot, stamp)
    )
    if name is not None:
        keyed.append(("session-name", SessionInfoEntry("", None, stamp, name)))
    shown: list[SessionEntry] = []
    seen: set[str] = set()
    parent: str | None = None
    for key, record in keyed:
        unique, count = key, 1
        while unique in seen:
            count += 1
            unique = f"{key}:{count}"
        seen.add(unique)
        if isinstance(record, (CustomEntry, CustomMessageEntry, SessionInfoEntry)):
            shown.append(replace(record, id=unique, parent_id=parent))
        else:
            shown.append(MessageEntry(unique, parent, stamp, _native(record)))
        parent = unique
    return shown


# A record before its place: an entry made but not yet placed, or a message.
Record = Any


def _records(snapshot: CompletedSnapshot, stamp: str = "") -> list[tuple[int, Record]]:
    """Each committed record, in the order ``durable_rpc.listed_records``
    lists them: a transcript message, or a ``custom`` or ``custom_message``
    entry not yet placed (its ID and parent set by the caller)."""
    found: list[tuple[int, Record]] = []
    displays = list(snapshot.displays)
    for index, message in enumerate((*snapshot.messages, None)):
        while displays and displays[0].after == index:
            display = displays.pop(0)
            data = None if display.data is None else display.data.thaw()
            entry = custom_entry_record(display.kind, data)
            if entry is not None:
                found.append(
                    (
                        display.entry_id,
                        CustomEntry("", None, stamp, entry.custom_type, entry.data),
                    )
                )
                continue
            custom = shown_record(display.kind, data)
            if custom is not None:
                found.append((display.entry_id, _custom_message(custom, stamp)))
        if message is None:
            break
        if message.custom is not None:
            found.append((message.entry_id, _custom_message(message.custom, stamp)))
        else:
            found.append((message.entry_id, message.decode()))
    return found


def _custom_message(custom: CustomMessageRecord, stamp: str) -> CustomMessageEntry:
    return CustomMessageEntry(
        "",
        None,
        stamp,
        custom.custom_type,
        custom.content,
        custom.display,
        custom.details,
    )


__all__ = [
    "IMPORT_REFUSED",
    "RELOAD_KEPT",
    "Exported",
    "Reloaded",
    "Transfer",
    "native_tree",
    "projected_entries",
    "reversed_tree",
]
