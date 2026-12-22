"""Explicit DE41 migration of one native JSONL tree into a durable store.

Opt-in only: ``pipy durable migrate`` (DE44b) is the one command that calls
it; no ordinary TUI, RPC, SDK or headless entry point does. Staging
strict-reads the source under the exclusive writer fence and copies the exact
records into a new durable store at its final path. The staged store is not a
product session: product open refuses it, and the legacy tree stays the sole
writer.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pipy_harness.durable_product_store import create_bound_store
from pipy_harness.native.agent.request import AgentProviderRequestSnapshot
from pipy_harness.native.durable.canonical_codec import decode_canonical
from pipy_harness.native.durable.generation_agent import AgentSource
from pipy_harness.native.durable.legacy_import import (
    IMPORT_VERSION,
    LegacyImportError,
    check_exact_import,
    check_no_execution,
    import_record,
    read_import,
    store_seq,
    write_import,
)
from pipy_harness.native.durable.ownership import (
    GUARD_SUFFIX,
    LOCK_SUFFIX,
    SIDECARS,
    StorageExistsError,
    StorageOwnershipError,
    StoragePathError,
    admit_request,
)
from pipy_harness.native.durable.ownership import _precheck as precheck
from pipy_harness.native.durable.ownership import _resolve as resolve_request
from pipy_harness.native.durable.ownership import _sync_directory as sync_directory
from pipy_harness.native.durable.product_binding import header
from pipy_harness.native.durable.product_values import (
    DurableProviderProfile,
)
from pipy_harness.native.durable.session_core import SyncTx
from pipy_harness.native.durable.sqlite import open_sqlite_storage
from pipy_harness.native.durable.storage import Storage
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.durable.tool_stops import write_ordinary
from pipy_harness.native.legacy_export import (
    ExportRefused,
    earlier_export,
    export_store,
    frozen_history,
)
from pipy_harness.native.session_activity import record_or_report
from pipy_harness.native.session_routes import (
    Route,
    RouteRecoveryRequired,
    publish_route,
    read_route,
    routes_selecting,
    same_file,
)
from pipy_harness.native.session_tree import (
    CompactionEntry,
    NativeSessionTree,
    _decode_file_entries_strict,
)
from pipy_harness.native.session_writer_fence import (
    claim_directory,
    claim_identity,
    rename_no_replace,
    stored_identity,
)

STAGE_PREFIX = ".pipy-stage-"
EXPORT_PREFIX = ".pipy-export-"


class LegacyMigrationError(ValueError):
    """The native tree cannot be migrated as requested."""


class StageUnsupported(LegacyMigrationError):
    """The tree is valid, but the requested binding cannot carry it yet."""


@dataclass(frozen=True, slots=True)
class SourceSnapshot:
    """The exact bytes of one strictly valid native tree and their fingerprint."""

    path: Path
    identity: str
    raw: bytes
    lines: tuple[str, ...]
    entry_ids: tuple[str, ...]
    cwd: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.raw).hexdigest()


@dataclass(frozen=True, slots=True)
class StagedSession:
    """A staged store; it is not selected and not a product session."""

    path: Path
    identity: str
    source: Path
    sha256: str


def _source_path(source: Path) -> Path:
    if not isinstance(source, Path):
        raise LegacyMigrationError("source must be a path")
    try:
        # The recorded path names the file itself, not a symlink to it.
        resolved = source.expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise LegacyMigrationError("native session file cannot be read") from exc
    if not resolved.is_file():
        raise LegacyMigrationError("not a native session file")
    return resolved


def decode_snapshot(path: Path, raw: bytes) -> SourceSnapshot:
    """Strict-read ``raw``; anything the strict reader would not accept refuses."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise LegacyMigrationError("native session is not UTF-8") from exc
    try:
        header, entries = _decode_file_entries_strict(text)
    except ValueError as exc:
        raise LegacyMigrationError(f"native session is not strictly valid: {exc}")
    if not text.endswith("\n"):
        raise LegacyMigrationError("unterminated native session record")
    lines = tuple(text[:-1].split("\n"))
    if len(lines) != 1 + len(entries):
        # Only one record per newline-terminated line is copied verbatim.
        raise LegacyMigrationError("native session records are not line separated")
    return SourceSnapshot(
        path,
        header.id,
        raw,
        lines,
        tuple(entry.id for entry in entries),
        header.cwd,
    )


def read_locked_source(source: Path) -> SourceSnapshot:
    """Read the tree while no writer holds it; the caller holds the fence."""
    try:
        raw = source.read_bytes()
    except OSError as exc:
        raise LegacyMigrationError("native session file cannot be read") from exc
    return decode_snapshot(source, raw)


def source_identity(source: Path) -> str:
    try:
        with source.open(encoding="utf-8", errors="replace") as reader:
            identity = stored_identity(reader)
    except (OSError, ValueError) as exc:
        # ValueError: undecodable bytes or JSON beyond the integer digit limit.
        raise LegacyMigrationError("native session file cannot be read") from exc
    if identity is None:
        raise LegacyMigrationError("not a native session file")
    return identity


def _identity_of(source: Path, expected: str | None) -> str:
    """The tree's identity, which must be ``expected`` when one is given.

    Each operation checks the tree again under the identity's fence, so a
    tree replaced after this read refuses there.
    """
    identity = source_identity(source)
    if expected is not None and identity != expected:
        raise LegacyMigrationError("native session identity changed")
    return identity


def _require_exact(given: Path, resolved: Path) -> None:
    """``given`` is its own resolved path, so the operation reads, compares
    and records exactly it. Checked when the call resolves it (the path it
    uses throughout) and again under the fence (no entry on the way became
    a symbolic link since it was selected)."""
    if resolved != given:
        raise LegacyMigrationError("native session path is not the selected tree")


def _require_identity(source: Path, identity: str) -> None:
    """Under the fence: the tree at ``source`` still names ``identity``.

    A path string can stay equal while the file behind it is replaced, so a
    repeated operation that reads no snapshot checks this before it
    acknowledges the route.
    """
    if source_identity(source) != identity:
        raise LegacyMigrationError("native session identity changed")


def _destination(destination: Path) -> Path:
    if not isinstance(destination, Path):
        raise LegacyMigrationError("destination must be a path")
    # As product open does: directory aliases resolve, the basename stays.
    expanded = destination.expanduser().absolute()
    return expanded.parent.resolve() / expanded.name


def _require_free(destination: Path) -> None:
    """Refuse a used or unsuitable destination name, by ``lstat`` only.

    Stricter than durable creation: a leftover lock or guard file of an
    earlier store also refuses, and a ``.jsonl`` name, which native session
    discovery would pick up, is never used.
    """
    if destination.name.lower().endswith(".jsonl"):
        raise LegacyMigrationError("destination cannot hold a durable store")
    if not destination.parent.is_dir():
        # Creating directories here would need their own durable sync.
        raise LegacyMigrationError("destination directory does not exist")
    for suffix in (LOCK_SUFFIX, GUARD_SUFFIX):
        if os.path.lexists(f"{destination}{suffix}"):
            raise LegacyMigrationError("destination already exists")
    try:
        request = admit_request(str(destination), "create")
        precheck(resolve_request(request), "create")
    except StorageExistsError as exc:
        raise LegacyMigrationError("destination already exists") from exc
    except (StoragePathError, OSError) as exc:
        raise LegacyMigrationError("destination cannot hold a durable store") from exc


def _sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_DIRECTORY)
    try:
        sync_directory(fd)
    finally:
        os.close(fd)


def _publish(private: Path, destination: Path) -> None:
    """Give the closed store its final name without replacing any name."""
    for suffix in SIDECARS:
        if os.path.lexists(f"{private}{suffix}"):
            raise LegacyMigrationError("staged store did not close cleanly")
    # The exclusive directory claim native replacement (export) holds from
    # its check to its rename: neither can take the other's free name.
    with claim_directory(destination.parent, exclusive=True):
        _require_free(destination)
        try:
            rename_no_replace(private, destination)
        except FileExistsError as exc:
            raise LegacyMigrationError("destination already exists") from exc
        except OSError as exc:
            # Durable stores live on local filesystems with a no-replace
            # rename; a hard-link fallback could strand a store with two names.
            raise LegacyMigrationError("destination cannot be published") from exc
    _sync_directory(destination.parent)


def stage_legacy_session(
    source: Path,
    destination: Path,
    *,
    workspace: Path,
    profile: DurableProviderProfile,
    tools: Mapping[str, ToolRegistration] | None = None,
    request_template: AgentProviderRequestSnapshot | None = None,
    agent: AgentSource | None = None,
    expected_identity: str | None = None,
    adopt: bool = False,
) -> StagedSession:
    """Copy one strictly valid tree into a new durable store at ``destination``.

    Synchronous; call it off the event loop. ``destination`` is the final
    path and the product header is bound to it. The store is written in a
    new private directory next to it and gets the final name only when it is
    complete and closed, without replacing any name. The exclusive identity
    fence is held from the read to the publication, so the stage matches the
    tree; an open writer makes this raise ``LegacyWriterBusy``. An existing
    destination always refuses and is neither opened nor removed. The legacy
    tree is not changed. ``adopt``: the ordinary reopen binds an agent
    without one here (the history agent with the built-in tools), which
    adopts the branch's system messages as ``agent`` does (DE44x).
    """
    source = _source_path(source)
    destination = _destination(destination)
    if not isinstance(workspace, Path):
        raise LegacyMigrationError("workspace must be a path")
    identity = _identity_of(source, expected_identity)
    with claim_identity(identity, exclusive=True):
        current = _current_route(identity)
        if current is not None and current.store == "sqlite":
            raise LegacyMigrationError("session is already migrated")
        _require_routed_tree(current, source)
        snapshot = read_locked_source(source)
        if snapshot.identity != identity:
            raise LegacyMigrationError("native session identity changed")
        if workspace.resolve() != Path(snapshot.cwd):
            raise LegacyMigrationError("workspace does not match the native session")
        _require_free(destination)
        if _routes_selecting(destination):
            raise LegacyMigrationError("destination is selected by a session route")
        record = {
            "version": IMPORT_VERSION,
            "identity": identity,
            "source": str(source),
            "sha256": snapshot.sha256,
            "size": len(snapshot.raw),
            "header": snapshot.lines[0],
        }
        rows = list(zip(snapshot.entry_ids, snapshot.lines[1:], strict=True))
        # A new directory only this call knows; it is removed afterwards.
        private = Path(tempfile.mkdtemp(prefix=STAGE_PREFIX, dir=destination.parent))
        try:
            # Owner-only whatever the umask, as durable storage creates them.
            private.chmod(0o700)
            store = private / "stage.sqlite"
            try:
                create_bound_store(
                    store,
                    destination,
                    workspace=workspace,
                    profile=profile,
                    request_template=request_template,
                    tools=tools,
                    legacy_import=identity,
                    extra=lambda tx: _write_stage(tx, record, rows),
                    agent=agent,
                )
            except Exception as exc:  # noqa: BLE001 - no paths or payloads
                raise LegacyMigrationError("staged store cannot be created") from exc
            if agent is not None or adopt:
                _require_adoptable(store, destination, workspace, snapshot)
            _publish(store, destination)
        finally:
            shutil.rmtree(private, ignore_errors=True)
        return StagedSession(destination, identity, source, snapshot.sha256)


def _require_adoptable(
    store: Path, destination: Path, workspace: Path, snapshot: SourceSnapshot
) -> None:
    """DE44r: an agent adopts the system messages the ordinary loop
    recorded on the branch (DE44l limit 7). It plans its sections against
    them by name and declares the tools they lack, but removes no imported
    declaration its catalog does not authorize: such a branch refuses
    ``imported_tools``, naming them, before the stage is published. Read
    from the snapshot held under the fence, as the coding context projects
    it (system anchors from messages and compaction checkpoints alike); a
    branch that does not project refuses at its first input, as before."""
    from .legacy_seed import _strict_tree, unadoptable_tools

    try:
        context = _strict_tree(snapshot.raw).build_coding_context()
    except Exception:  # noqa: BLE001 - the seed proof refuses it later
        return
    if not context.system_anchors:
        return
    try:
        storage = open_sqlite_storage(
            str(store), mode="open", schema_policy="validate_current"
        )
        try:
            value = header(storage, destination, workspace.resolve())
        finally:
            storage.close()
        template = decode_canonical(value["template"])
    except Exception as exc:  # noqa: BLE001 - no paths or payloads
        raise LegacyMigrationError("staged store cannot be created") from exc
    assert type(template) is AgentProviderRequestSnapshot
    names = unadoptable_tools(
        template.request, (message for _, message in context.system_anchors)
    )
    if names:
        raise StageUnsupported(
            "imported_tools: the session's history declares or removes "
            "tools the extension and MCP catalog does not offer as declared ("
            # Imported names are any nonempty string: quoted and escaped.
            + ", ".join(map(repr, names))
            + "); stage with them bound, or with --no-tools"
        )


def _write_stage(
    tx: SyncTx, record: dict[str, Any], rows: list[tuple[str, str]]
) -> None:
    """The stage's creation commit beside its header: the imported history
    and (DE44k) the ordinary loop's tool stops, as the ordinary binding
    stores them in a store's creation commit. Activation selects this
    commit unchanged, so an ordinary route continues the session with tools
    under the same stops."""
    write_import(tx, record, rows)
    write_ordinary(tx)


@dataclass(frozen=True, slots=True)
class ValidatedStage:
    """A stage whose every branch matched its source while it was fenced."""

    path: Path
    identity: str
    source: Path
    sha256: str
    entries: int


def _open_stage(path: Path) -> Storage:
    """Own the stage; an open product session or another owner refuses."""
    try:
        return open_sqlite_storage(
            str(path), mode="open", schema_policy="validate_current"
        )
    except StorageOwnershipError as exc:
        raise LegacyMigrationError("destination is in use") from exc
    except Exception as exc:  # noqa: BLE001 - no store paths or payloads in errors
        raise LegacyMigrationError("destination is not a valid staged store") from exc


def _stage_contents(
    storage: Storage, path: Path, workspace: Path
) -> tuple[dict[str, Any], bytes]:
    """Read a stage's import record and bytes; check binding and fingerprint.

    The product header must bind exactly ``path`` and ``workspace``, mark the
    imported session and carry no input or run, so no execution state exists.
    """
    try:
        bound = header(storage, path, workspace)
        record, lines = read_import(storage)
        check_exact_import(storage, lines)
    except Exception as exc:  # noqa: BLE001 - damage of any kind refuses
        raise LegacyMigrationError("destination is not a valid staged store") from exc
    try:
        check_no_execution(storage, bound["conversation"])
    except LegacyImportError as exc:
        raise LegacyMigrationError("staged store has execution state") from exc
    except Exception as exc:  # noqa: BLE001 - no store paths in errors
        raise LegacyMigrationError("destination is not a valid staged store") from exc
    if (
        bound.get("legacy_import") != record["identity"]
        or bound["initial_generation"] is not None
        or "latest_generation" in bound
        or "initial_request_id" in bound
    ):
        raise LegacyMigrationError("destination is not a valid staged store")
    try:
        data = "\n".join([record["header"], *(line for _, line in lines), ""]).encode()
    except UnicodeEncodeError as exc:
        raise LegacyMigrationError(
            "staged store does not match its import record"
        ) from exc
    if (
        record.get("size") != len(data)
        or record.get("sha256") != hashlib.sha256(data).hexdigest()
    ):
        raise LegacyMigrationError("staged store does not match its import record")
    return record, data


def _tree(raw: bytes) -> NativeSessionTree:
    header_record, entries = _decode_file_entries_strict(raw.decode("utf-8"))
    tree = NativeSessionTree(header=header_record, path=None, persist=False)
    tree._load_entries(entries)
    return tree


def _replay(source: bytes, staged: bytes) -> int:
    """Compare both trees entry by entry, then every branch and its contexts."""
    try:
        return _compare(source, staged)
    except LegacyMigrationError:
        raise
    except Exception as exc:  # noqa: BLE001 - e.g. a summary too long to project
        raise LegacyMigrationError("staged history cannot be replayed") from exc


def _differs(left: object, right: object) -> bool:
    # Opaque payloads may hold NaN, which never equals itself; the textual
    # form compares such values as written.
    return left != right and repr(left) != repr(right)


def _compare(source: bytes, staged: bytes) -> int:
    before, after = _tree(source), _tree(staged)
    if (
        _differs(before.header, after.header)
        or before.leaf_id != after.leaf_id
        or before.labels_by_id != after.labels_by_id
        or before.name != after.name
        or [e.id for e in before.entries] != [e.id for e in after.entries]
    ):
        raise LegacyMigrationError("staged history differs from its source")
    if any(_differs(entry, after.by_id[entry.id]) for entry in before.entries):
        raise LegacyMigrationError("staged history differs from its source")
    # Every branch ends at a leaf (an entry without children); the stored
    # leaf is checked too. Branches of inner entries are prefixes of these.
    parents = {entry.parent_id for entry in before.entries}
    leaves = [e.id for e in before.entries if e.id not in parents]
    # A compaction drops earlier entries from later projections, so the
    # entry before each compaction and the compaction itself are endpoints.
    cuts = [
        point
        for e in before.entries
        if isinstance(e, CompactionEntry)
        for point in (e.parent_id, e.id)
    ]
    for leaf in dict.fromkeys([*leaves, *cuts, before.leaf_id]):
        if leaf is None:
            continue
        before.set_leaf(leaf)
        after.set_leaf(leaf)
        if (
            _differs(before.get_branch(), after.get_branch())
            or _differs(before.build_context(), after.build_context())
            or _differs(before.build_coding_context(), after.build_coding_context())
        ):
            raise LegacyMigrationError("staged history differs from its source")
    return len(before.entries)


def _fenced_snapshot(source: Path, identity: str, workspace: Path) -> SourceSnapshot:
    """Strict-read the source; the caller holds the exclusive fence."""
    snapshot = read_locked_source(source)
    if snapshot.identity != identity:
        raise LegacyMigrationError("native session identity changed")
    if workspace.resolve() != Path(snapshot.cwd):
        raise LegacyMigrationError("workspace does not match the native session")
    return snapshot


def _validate_open(
    storage: Storage,
    snapshot: SourceSnapshot,
    destination: Path,
    workspace: Path,
    exact_source: bool = False,
) -> int:
    """``exact_source``: the stage must have recorded the resolved source
    path itself, not another spelling or hard link of the same file."""
    record, data = _stage_contents(storage, destination, workspace)
    recorded = str(record.get("source"))
    if record["identity"] != snapshot.identity or not (
        recorded == str(snapshot.path)
        if exact_source
        else same_file(snapshot.path, recorded)
    ):
        raise LegacyMigrationError("destination stages another source")
    if data != snapshot.raw or record["sha256"] != snapshot.sha256:
        raise LegacyMigrationError("source changed since it was staged")
    return _replay(snapshot.raw, data)


def _staged_source(storage: Storage) -> str:
    try:
        record = import_record(storage)
    except Exception as exc:  # noqa: BLE001 - no store paths in errors
        raise LegacyMigrationError("destination is not a valid staged store") from exc
    if record is None or type(record.get("source")) is not str:
        raise LegacyMigrationError("destination is not a valid staged store")
    return str(record["source"])


def validate_staged_session(
    source: Path,
    destination: Path,
    *,
    workspace: Path,
    expected_identity: str | None = None,
    exact_source: bool = False,
) -> ValidatedStage:
    """Check a stage against its source under the exclusive identity fence.

    Synchronous; call it off the event loop. The source must be strictly
    valid and byte for byte what was staged (path, size and SHA-256 included),
    and the stage's binding and rows must be intact. Every branch and both
    native context projections are then compared. No record is written on
    either side; an open writer raises ``LegacyWriterBusy``.
    """
    given = source
    source = _source_path(source)
    destination = _destination(destination)
    if not isinstance(workspace, Path):
        raise LegacyMigrationError("workspace must be a path")
    if exact_source:
        # Before anything reads the file the path resolved to.
        _require_exact(given, source)
    identity = _identity_of(source, expected_identity)
    with claim_identity(identity, exclusive=True):
        if exact_source:
            _require_exact(given, _source_path(given))
        snapshot = _fenced_snapshot(source, identity, workspace)
        storage = _open_stage(destination)
        try:
            entries = _validate_open(
                storage, snapshot, destination, workspace.resolve(), exact_source
            )
        finally:
            storage.close()
    return ValidatedStage(destination, identity, source, snapshot.sha256, entries)


def _route_error(exc: RouteRecoveryRequired) -> LegacyMigrationError:
    return LegacyMigrationError(f"session route needs recovery: {exc}")


def _current_route(identity: str) -> Route | None:
    try:
        return read_route(identity, settle=True)
    except RouteRecoveryRequired as exc:
        raise _route_error(exc) from exc


def _routes_selecting(path: Path) -> list[Route]:
    try:
        return routes_selecting(path)
    except RouteRecoveryRequired as exc:
        raise _route_error(exc) from exc


def _require_routed_tree(route: Route | None, source: Path) -> None:
    """A record selecting a native tree admits only that tree as the source."""
    if (
        route is not None
        and route.store == "jsonl"
        and not same_file(source, route.path)
    ):
        raise LegacyMigrationError("session route selects another tree")


def _check_selected(route: Route, destination: Path, workspace: Path) -> None:
    try:
        storage = _open_stage(destination)
    except LegacyMigrationError as exc:
        if "in use" in str(exc):
            raise
        raise LegacyMigrationError(
            "session route needs recovery: the selected store is unusable"
        ) from exc
    try:
        record, _data = _stage_contents(storage, destination, workspace)
    except LegacyMigrationError as exc:
        raise LegacyMigrationError(
            "session route needs recovery: the selected store does not match"
        ) from exc
    finally:
        storage.close()
    if record.get("source") != route.source or record.get("sha256") != route.sha256:
        raise LegacyMigrationError(
            "session route needs recovery: the selected store does not match"
        )


def activate_staged_session(
    source: Path,
    destination: Path,
    *,
    workspace: Path,
    expected_identity: str | None = None,
    exact_source: bool = False,
) -> Route:
    """Make a validated stage the only writable store of its session.

    Synchronous; call it off the event loop. Under the exclusive identity
    fence and while it owns the stage (an open writer or an open product
    session refuses), the stage is validated again and one routing record
    selecting it is published atomically. Publishing that record is the cut:
    native writers of the identity are refused from then on. Repeating the
    activation of the same stage returns the published route.
    """
    given = source
    source = _source_path(source)
    destination = _destination(destination)
    if not isinstance(workspace, Path):
        raise LegacyMigrationError("workspace must be a path")
    if exact_source:
        _require_exact(given, source)
    identity = _identity_of(source, expected_identity)
    with claim_identity(identity, exclusive=True):
        if exact_source:
            _require_exact(given, _source_path(given))
        current = _current_route(identity)
        if current is not None and current.store == "sqlite":
            if exact_source and current.source != str(source):
                raise LegacyMigrationError("destination stages another source")
            if current.path != str(destination) or not same_file(
                source, current.source
            ):
                raise LegacyMigrationError(
                    "session is already migrated to another store"
                )
            # A repeated activation acknowledges only a durable record that
            # still selects this intact stage, for the tree of this session.
            _require_identity(source, identity)
            _check_selected(current, destination, workspace.resolve())
            return current
        _require_routed_tree(current, source)
        snapshot = _fenced_snapshot(source, identity, workspace)
        storage = _open_stage(destination)
        try:
            _validate_open(
                storage, snapshot, destination, workspace.resolve(), exact_source
            )
            # The stage's name must survive a power loss before a durable
            # record selects it (staging may have died before its sync).
            _sync_directory(destination.parent)
            route = Route(
                identity,
                1 if current is None else current.generation + 1,
                "sqlite",
                str(destination),
                # The spelling the stage recorded, so product open and a
                # repeated activation match it whatever alias was passed.
                _staged_source(storage),
                snapshot.sha256,
                _store_seq(storage),
            )
            publish_route(route)
            # DE44a: rank the session by its activation until a writer opens
            # it; the route is published, so a failure is only reported.
            record_or_report(destination, identity, route.generation)
        finally:
            storage.close()
        return route


def _store_seq(storage: Storage) -> int:
    try:
        return store_seq(storage)
    except Exception as exc:  # noqa: BLE001 - no store paths in errors
        raise LegacyMigrationError("destination is not a valid staged store") from exc


def reverse_migration(
    source: Path,
    destination: Path,
    *,
    workspace: Path,
    expected_identity: str | None = None,
) -> Route:
    """Select the native tree again, with the store's new writes exported.

    Synchronous; call it off the event loop. Under the exclusive identity
    fence and while it owns the selected store, a store that committed
    nothing since its activation (same commit sequence) must still hold
    exactly the imported history, and the frozen tree its activated
    fingerprint; the tree is selected unchanged. A store with new writes is
    exported instead: its seeded history must be representable and proven
    (``legacy_export``), the export replaces the tree in one rename, and the
    tree is selected with the export's fingerprint. Either way a new route
    generation is published; the record is never deleted. Repeating it
    returns the published route.
    """
    source = _source_path(source)
    destination = _destination(destination)
    if not isinstance(workspace, Path):
        raise LegacyMigrationError("workspace must be a path")
    identity = _identity_of(source, expected_identity)
    with claim_identity(identity, exclusive=True):
        current = _current_route(identity)
        if current is None:
            raise LegacyMigrationError("session is not migrated")
        if current.store == "jsonl":
            if same_file(source, current.path):
                # Still this session's tree, read under the fence.
                _require_identity(source, identity)
                return current
            raise LegacyMigrationError("session route selects another tree")
        if current.path != str(destination) or not same_file(source, current.source):
            raise LegacyMigrationError("session route selects another store")
        storage = _open_stage(destination)
        try:
            if current.seq is not None and _store_seq(storage) != current.seq:
                sha256 = _export_writes(
                    storage, current, source, destination, workspace
                )
            else:
                snapshot = _fenced_snapshot(source, identity, workspace)
                if snapshot.sha256 != current.sha256:
                    raise LegacyMigrationError("frozen native session changed")
                _require_unchanged(storage, current, snapshot, destination, workspace)
                sha256 = snapshot.sha256
            # Native appends are not synced: the selected tree's bytes and
            # name must be durable before a record selects it.
            _sync_tree(source)
            route = Route(
                identity,
                current.generation + 1,
                "jsonl",
                str(source),
                str(source),
                sha256,
            )
            publish_route(route)
        finally:
            storage.close()
        return route


def _export_writes(
    storage: Storage,
    route: Route,
    source: Path,
    destination: Path,
    workspace: Path,
) -> str:
    """Write the proven export of the store's new writes over the tree.

    The tree may be the frozen snapshot or hold an earlier export that a
    process death left unselected; anything else changed outside the fence
    and refuses. Returns the exported tree's SHA-256.
    """
    bound, frozen = _selected_history(storage, route, destination, workspace)
    current, times = _tree_after(source, frozen, route.identity, workspace)
    try:
        export = export_store(storage, bound, frozen, times)
    except ExportRefused as exc:
        raise LegacyMigrationError(_cannot_export(exc.reason)) from exc
    if not export.raw.startswith(current):
        # Records after the frozen ones that this export does not repeat.
        raise LegacyMigrationError("frozen native session changed")
    if export.raw != current:
        _write_tree(source, export.raw)
    return export.sha256


def _selected_history(
    storage: Storage, route: Route, destination: Path, workspace: Path
) -> tuple[dict[str, Any], bytes]:
    """The store's valid product header and the frozen bytes the route names."""
    try:
        bound = header(storage, destination, workspace.resolve())
    except Exception as exc:  # noqa: BLE001 - no store paths in errors
        raise LegacyMigrationError("destination is not a valid staged store") from exc
    if bound.get("legacy_import") != route.identity:
        raise LegacyMigrationError("destination is not a valid staged store")
    try:
        frozen = frozen_history(storage)
    except ExportRefused as exc:
        raise LegacyMigrationError(_cannot_export(exc.reason)) from exc
    if hashlib.sha256(frozen).hexdigest() != route.sha256:
        raise LegacyMigrationError(
            "session route needs recovery: the selected store does not match"
        )
    return bound, frozen


def _tree_after(
    source: Path, frozen: bytes, identity: str, workspace: Path
) -> tuple[bytes, dict[str, str]]:
    """The tree's bytes: frozen, or frozen and an earlier export's records.

    Returns them with the earlier records' times, so the export repeats them.
    """
    try:
        current = source.read_bytes()
    except OSError as exc:
        raise LegacyMigrationError("native session file cannot be read") from exc
    times = {} if current == frozen else earlier_export(current, frozen)
    if times is None:
        raise LegacyMigrationError("frozen native session changed")
    snapshot = decode_snapshot(source, current)
    if snapshot.identity != identity:
        raise LegacyMigrationError("native session identity changed")
    if workspace.resolve() != Path(snapshot.cwd):
        raise LegacyMigrationError("workspace does not match the native session")
    return current, times


def _cannot_export(reason: str) -> str:
    return f"durable store has new writes that cannot be exported: {reason}"


def _write_tree(source: Path, data: bytes) -> None:
    """Replace the tree by ``data`` in one rename, after syncing the bytes.

    No native writer is admitted while the route selects the store, and the
    caller holds the exclusive identity fence; the directory claim keeps
    native export replacement and deletion out. A process death leaves the
    old or the new tree, and at worst a ``.pipy-export-*.tmp`` file.
    """
    try:
        mode = stat.S_IMODE(os.stat(source).st_mode)
        fd, name = tempfile.mkstemp(
            dir=source.parent, prefix=EXPORT_PREFIX, suffix=".tmp"
        )
    except OSError as exc:
        raise LegacyMigrationError("native session file cannot be exported") from exc
    staged = Path(name)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as writer:
            writer.write(data)
            writer.flush()
            sync_directory(writer.fileno())
        _install_tree(staged, source)
    except OSError as exc:
        staged.unlink(missing_ok=True)
        raise LegacyMigrationError("native session file cannot be exported") from exc
    except BaseException:
        staged.unlink(missing_ok=True)
        raise


def _install_tree(staged: Path, source: Path) -> None:
    # The exclusive directory claim native export replacement and deletion
    # hold from their check to their rename or unlink.
    with claim_directory(source.parent, exclusive=True):
        os.replace(staged, source)


def _require_unchanged(
    storage: Storage,
    route: Route,
    snapshot: SourceSnapshot,
    destination: Path,
    workspace: Path,
) -> None:
    """No commit since activation, and still exactly the imported history."""
    if route.seq is None:
        raise LegacyMigrationError(
            "session route predates commit tracking; reverse migration "
            "cannot prove the store unchanged"
        )
    if _store_seq(storage) != route.seq:
        raise LegacyMigrationError(_NEW_WRITES)
    try:
        _validate_open(storage, snapshot, destination, workspace.resolve())
    except LegacyMigrationError as exc:
        if "execution state" not in str(exc):
            raise
        raise LegacyMigrationError(_NEW_WRITES) from exc


def _sync_tree(source: Path) -> None:
    """Make the tree durable and prove a native writer can append to it."""
    try:
        # Opened for appending (nothing is written): a tree that cannot be
        # appended to must not become the selected writer.
        fd = os.open(source, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
        try:
            sync_directory(fd)
        finally:
            os.close(fd)
        # Native creation does not sync new directories: every entry on the
        # way to the tree that pipy may have created must be durable, or the
        # route is not published.
        # The tree's own directory always: a native writer opens it to
        # take its directory claim.
        _sync_directory(source.parent)
        for directory in source.parent.parents:
            _sync_created_directory(directory)
    except OSError as exc:
        raise LegacyMigrationError(
            "native session file cannot be appended to or synced"
        ) from exc


def _sync_created_directory(directory: Path) -> None:
    """Sync ``directory``; tolerate one pipy cannot have created unsynced.

    A directory that cannot be opened is skipped only when this process
    cannot create entries in it either (traversal only; the access check
    honours ACLs): pipy cannot then have created the tree's path through it,
    so it needs no sync from pipy, just as activation never syncs above the
    lock root's parent. Any other failure refuses.
    """
    try:
        _sync_directory(directory)
    except PermissionError:
        if os.access(directory, os.W_OK):
            raise


_NEW_WRITES = "durable store has new writes since its activation"
