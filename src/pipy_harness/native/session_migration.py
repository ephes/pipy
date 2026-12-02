"""Explicit DE41 migration of one native JSONL tree into a durable store.

Opt-in only: no CLI, TUI or SDK entry point calls this module. Staging
strict-reads the source under the exclusive writer fence and copies the exact
records into a new durable store at its final path. The staged store is not a
product session: product open refuses it, and the legacy tree stays the sole
writer.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from pipy_harness.durable_product_api import create_bound_store
from pipy_harness.native.agent.request import AgentProviderRequestSnapshot
from pipy_harness.native.durable.legacy_import import IMPORT_VERSION, write_import
from pipy_harness.native.durable.ownership import (
    GUARD_SUFFIX,
    LOCK_SUFFIX,
    SIDECARS,
    StorageExistsError,
    StoragePathError,
    admit_request,
)
from pipy_harness.native.durable.ownership import _precheck as precheck
from pipy_harness.native.durable.ownership import _resolve as resolve_request
from pipy_harness.native.durable.ownership import _sync_directory as sync_directory
from pipy_harness.native.durable.product_values import DurableProviderProfile
from pipy_harness.native.durable.tool_execution import ToolRegistration
from pipy_harness.native.session_tree import _decode_file_entries_strict
from pipy_harness.native.session_writer_fence import (
    claim_identity,
    rename_no_replace,
    stored_identity,
)

STAGE_PREFIX = ".pipy-stage-"


class LegacyMigrationError(ValueError):
    """The native tree cannot be migrated as requested."""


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
    _require_free(destination)
    try:
        rename_no_replace(private, destination)
    except FileExistsError as exc:
        raise LegacyMigrationError("destination already exists") from exc
    except OSError as exc:
        # Durable stores live on local filesystems with a no-replace rename;
        # a hard-link fallback could strand a store with two names.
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
) -> StagedSession:
    """Copy one strictly valid tree into a new durable store at ``destination``.

    Synchronous; call it off the event loop. ``destination`` is the final
    path and the product header is bound to it. The store is written in a
    new private directory next to it and gets the final name only when it is
    complete and closed, without replacing any name. The exclusive identity
    fence is held from the read to the publication, so the stage matches the
    tree; an open writer makes this raise ``LegacyWriterBusy``. An existing
    destination always refuses and is neither opened nor removed. The legacy
    tree is not changed.
    """
    source = _source_path(source)
    destination = _destination(destination)
    if not isinstance(workspace, Path):
        raise LegacyMigrationError("workspace must be a path")
    identity = source_identity(source)
    with claim_identity(identity, exclusive=True):
        snapshot = read_locked_source(source)
        if snapshot.identity != identity:
            raise LegacyMigrationError("native session identity changed")
        if workspace.resolve() != Path(snapshot.cwd):
            raise LegacyMigrationError("workspace does not match the native session")
        _require_free(destination)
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
                    extra=lambda tx: write_import(tx, record, rows),
                )
            except Exception as exc:  # noqa: BLE001 - no paths or payloads
                raise LegacyMigrationError("staged store cannot be created") from exc
            _publish(store, destination)
        finally:
            shutil.rmtree(private, ignore_errors=True)
        return StagedSession(destination, identity, source, snapshot.sha256)
