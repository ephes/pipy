"""The product writer's two activity-marker writes (DE44a).

A product writer of a discoverable store (a born-durable session or the
store a DE41 route selects) records the marker after product validation at
acquisition, before its first admission, and again at close while it still
holds the lease (``session_activity``). An explicit path-bound store without
an outer session identity is not discovered and gets no marker.
"""

from __future__ import annotations

from pathlib import Path

from ..session_activity import record_activity, record_or_report
from ..session_writer_fence import WriterFenceUnavailable
from .product_binding import header
from .product_values import DurableProductError
from .session_core import Session
from .sqlite import SqliteStorage


def writer_identity(
    session: Session, path: Path, workspace: Path
) -> tuple[str, int | None] | None:
    """The identity and route generation this writer marks, if any."""
    return binding_of(header(session._owner.storage, path, workspace), path)


Binding = tuple[str | None, int | None]


def require_binding(value: dict[str, object], path: Path, expected: object) -> None:
    """Refuse ``stale`` unless the store still binds the selected identity.

    ``expected`` is the selection's ``(session_id, route_generation)``:
    ``(None, None)`` expects a store without an outer identity (an explicit
    path-bound store or an unselected stage). ``None`` checks nothing. A
    born-durable identity must also have no DE41 route (discovery lists the
    route's session for that ID instead).
    Under the lease the header and route must still say so, or a
    replacement store would be adopted.
    """
    binding_option(expected)
    if expected is None:
        return
    found = binding_of(value, path)
    if (found if found is not None else (None, None)) != expected:
        raise DurableProductError("stale")
    if found is not None and found[1] is None:
        # A born-durable identity: a DE41 route published for the same ID
        # since the selection now names that ID's session (discovery no
        # longer lists this store for it).
        from ..session_routes import RouteRecoveryRequired, read_route

        try:
            routed = read_route(found[0])
        except RouteRecoveryRequired:
            raise DurableProductError("recovery_required") from None
        except WriterFenceUnavailable:
            routed = None
        if routed is not None:
            raise DurableProductError("stale")


def binding_option(expected: object) -> None:
    """An expectation is ``None`` or ``(identity or None, generation or None)``.

    A generation needs an identity.
    """
    if expected is None:
        return
    if type(expected) is not tuple or len(expected) != 2:
        raise DurableProductError("invalid_request")
    session_id, generation = expected
    if session_id is not None and type(session_id) is not str:
        raise DurableProductError("invalid_request")
    if generation is not None and (
        session_id is None or type(generation) is not int or generation < 1
    ):
        raise DurableProductError("invalid_request")


def binding_of(value: dict[str, object], path: Path) -> tuple[str, int | None] | None:
    """A header's outer identity and the route generation selecting ``path``."""
    from ..session_routes import RouteRecoveryRequired, read_route

    session_id = value.get("session_id")
    if session_id is not None:
        return str(session_id), None
    legacy = value.get("legacy_import")
    if legacy is None:
        return None
    try:
        # Stable while the lease is held: activation and reverse own the store.
        route = read_route(str(legacy))
    except RouteRecoveryRequired:
        raise DurableProductError("recovery_required") from None
    if route is None or route.store != "sqlite" or route.path != str(path):
        return None
    return str(legacy), route.generation


def mark_writer(session: Session, path: Path, workspace: Path) -> None:
    """Record the acquisition marker and arm the one at close.

    A failed acquisition write refuses the open (the caller releases the
    lease); a failed close write is reported as a diagnostic only.
    """
    found = writer_identity(session, path, workspace)
    if found is None:
        return
    identity, generation = found
    try:
        record_activity(path, identity, generation)
    except (OSError, WriterFenceUnavailable):
        raise DurableProductError("unavailable") from None
    backend = session._owner._backend
    if isinstance(backend, SqliteStorage):
        backend.before_release = lambda: record_or_report(path, identity, generation)


__all__ = [
    "Binding",
    "binding_option",
    "binding_of",
    "mark_writer",
    "require_binding",
    "writer_identity",
]
