"""Mutate only the identity and kind that the picker displayed."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from .durable.ownership import SIDECARS
from .durable.product_activity import require_binding
from .durable.product_binding import header
from .durable.product_values import DurableProductError
from .durable.recovery_catalog import HEADER
from .durable.session_core import Session
from .durable.sqlite import SqliteStorage
from .durable.sqlite_connection import open_owned_database
from .session_children import set_name
from .session_discovery import SessionCandidate, _sync_directory
from .session_tree_commands import delete_native_session, rename_native_session
from .session_writer_fence import claim_directory, claim_identity


def edit_candidate(candidate: SessionCandidate, name: str | None) -> None:
    path, sid = candidate.path, candidate.session_id
    if candidate.recovery or candidate.generation is not None or path.is_symlink():
        raise ValueError("This session is routed or unavailable")
    if candidate.kind == "jsonl":
        if name is None:
            ok, reason = delete_native_session(path, expected_id=sid)
            if not ok:
                raise ValueError(reason)
        else:
            rename_native_session(path, name, expected_id=sid)
        return
    if path != candidate.listed.absolute() or not sid:
        raise ValueError("Select the original session file")
    try:
        with claim_directory(path.parent, exclusive=True), claim_identity(sid):
            _edit_store(path, candidate, name)
    except (OSError, RuntimeError, sqlite3.Error) as failed:
        raise ValueError("Session changed or is in use") from failed


def _edit_store(path: Path, candidate: SessionCandidate, name: str | None) -> None:
    db = open_owned_database(str(path), mode="open", schema_policy="validate_current")
    try:
        storage = SqliteStorage(db)
        value = header(storage, path, Path(candidate.cwd))
        require_binding(value, path, (candidate.session_id, None))
        if (
            candidate.file != db.owner.database_identity
            or (value.get("session_name") or None) != candidate.name
        ):
            raise DurableProductError("stale")
        if name is not None:
            with_session = Session(storage)
            try:
                with_session.commit(lambda tx: set_name(tx.doc(HEADER), name))
            finally:
                with_session.close()
        else:

            def remove() -> None:
                # A reader still using the WAL must finish before deletion.
                if any(os.path.lexists(f"{path}{s}") for s in SIDECARS):
                    raise DurableProductError("busy")
                path.unlink()
                _sync_directory(path.parent)

            db.close(after_close=remove)
    finally:
        db.close()
