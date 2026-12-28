"""The transaction a host's ``commit(callback)`` receives (DE43e), and the
marker of the commit a task runs in."""

from __future__ import annotations

import asyncio
import contextvars
import functools
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypeVar

from pipy_harness.native.agent.messages import AgentUserMessage

from .native.durable.documents import Doc, define_doc
from .native.durable.legacy_import import SEED_KIND
from .native.durable.product_values import (
    DurableAdmission,
    DurableProductError,
    refuse_options,
)
from .native.durable.records import OMITTED, EntryRecord
from .native.durable.session import SessionClosedError
from .native.durable.session_core import AsyncTx
from .native.durable.submissions import ForeignTransaction
from .native.durable.tx import Draft, ReadAfterWrite

if TYPE_CHECKING:
    from .durable_product_api import DurableProductSession

T = TypeVar("T")
Tree = dict[str, Any]

HOST_PREFIX = "host."

_HOST_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")


def _never_checkpoint(_value: object, _ops: object, _info: object) -> bool:
    return False


@functools.lru_cache(maxsize=128)
def _host_document_cached(name: str) -> Doc[Tree]:
    return define_doc(
        HOST_PREFIX + name,
        1,
        "conversation",
        dict,
        "latest",
        "initial",
        checkpoint_when=_never_checkpoint,
    )


def _host_document(name: object) -> Doc[Tree]:
    """The ``host.<name>`` conversation document of a host commit."""
    if type(name) is not str or _HOST_NAME.fullmatch(name) is None:
        raise DurableProductError("invalid_request")
    return _host_document_cached(name)


@dataclass(slots=True)
class _HostScope:
    """The host commit a task runs in; product calls from it are reentrant."""

    product: DurableProductSession
    active: bool = True


# Every host commit the current task runs in, outermost first: a commit
# nested in another product's callback keeps the outer product reentrant.
_HOST_COMMIT: contextvars.ContextVar[tuple[_HostScope, ...]] = contextvars.ContextVar(
    "pipy_durable_host_commit", default=()
)


class DurableHostTransaction:
    """The transaction a ``commit(callback)`` callback receives (Pi ``Tx``, narrowed).

    It admits through the product's shared admission and writes only the
    host's own data: ``host.<name>`` documents of the product conversation
    and display-only entries. It is valid only while its callback runs; a
    later call refuses ``invalid_request``.
    """

    __slots__ = ("_cid", "_open", "_product", "_tx")

    def __init__(
        self, product: DurableProductSession, tx: AsyncTx, cid: int | None = None
    ) -> None:
        self._product = product
        self._tx = tx
        self._open = True
        # The conversation bound when the commit started (a fork rebinds it).
        self._cid = product._conversation_id if cid is None else cid

    def _live(self) -> None:
        if not self._open:
            raise DurableProductError("invalid_request")
        if asyncio.get_running_loop() is not self._product._loop:
            raise DurableProductError("wrong_loop")

    async def _guarded(self, work: Callable[[], Awaitable[T]]) -> T:
        self._live()
        try:
            return await work()
        except DurableProductError:
            raise
        except (ForeignTransaction, ReadAfterWrite):
            # An admission after the commit's first table write (Pi
            # ReadAfterWrite) or outside its own commit.
            raise DurableProductError("invalid_request") from None
        except SessionClosedError:
            raise DurableProductError("closed") from None
        except Exception:  # noqa: BLE001 - private backend payloads stay private
            raise DurableProductError from None

    async def submit(
        self,
        content: str | AgentUserMessage,
        *,
        request_id: str | None = None,
        when_idle: str | None = None,
        when_busy: str | None = None,
        on_abort: str | None = None,
        **unsupported: object,
    ) -> DurableAdmission:
        """Admit one input in this commit (Pi ``submit(tx, draft)``).

        The same rules as ``DurableProductSession.submit``; it must precede
        the commit's first table write, also another admission's.
        """
        refuse_options(unsupported)
        if content is None:
            raise DurableProductError("invalid_request")
        return await self._guarded(
            lambda: self._product._submit_in_commit(
                self._tx,
                content,
                request_id=request_id,
                when_idle=when_idle,
                when_busy=when_busy,
                on_abort=on_abort,
            )
        )

    async def submit_continue(
        self, *, request_id: str | None = None, **unsupported: object
    ) -> DurableAdmission:
        """Admit a continue in this commit (``submit_continue``'s rules)."""
        refuse_options(unsupported)
        return await self._guarded(
            lambda: self._product._submit_in_commit(
                self._tx, kind="continue", request_id=request_id
            )
        )

    async def document(self, name: str) -> Draft:
        """The mutable ``host.<name>`` document of the product conversation.

        A JSON object, empty until first written; changes commit with this
        transaction. ``name`` is 1-128 ASCII letters, digits, ``_``, ``.``
        or ``-`` and does not start with ``.`` or ``-``.
        """
        token = _host_document(name)

        async def acquire() -> Draft:
            draft: Draft = await self._tx.doc(token, conversation_id=self._cid)
            return draft

        return await self._guarded(acquire)

    async def append_entry(self, kind: str, data: object = OMITTED) -> int:
        """Append a display-only entry; returns its entry ID.

        ``kind`` is the host's own (not ``pi.`` or ``pipy.``); ``data`` is
        JSON. The entry carries no model message: the model's context does
        not include it; the completed view returns it under ``displays``.
        As in Pi, it may precede the conversation's first admission.
        """
        cid = self._cid
        if (
            type(kind) is not str
            or not kind
            or kind.startswith(("pi.", "pipy."))
            or kind == SEED_KIND
        ):
            raise DurableProductError("invalid_request")
        draft: Tree = {"kind": kind}
        if data is not OMITTED:
            draft["data"] = data
        try:
            # Validate before the table write, so a refusal writes nothing.
            EntryRecord({**draft, "id": 1, "conversationId": cid})
        except Exception:  # noqa: BLE001 - no host data in errors
            raise DurableProductError("invalid_request") from None

        async def append() -> int:
            record: EntryRecord = await self._tx.append_entry(cid, draft)
            return record.id

        return await self._guarded(append)
