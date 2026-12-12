"""Private provider text of ordinary inputs with ``@path`` references (DE44t).

The ordinary loop sends an accepted prompt's ``@path`` excerpts as a
transient overlay: every request of that turn carries the prompt's text with
its bounded excerpts, the session stores the typed text, and a later turn's
request carries the typed text. A durable run must send the same requests
after SIGKILL, a retry or a reopen, so the excerpt text is stored with the
submission in its admission's commit (``REFERENCE``) and generation reads it
for the run the input is placed in (``run_references``, ``referenced``).
Nothing else reads it: views, events, reports and children show the stored
text. A fork starts without it (``fork: "initial"``); its run is over.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any, cast

from pipy_harness.native.agent.content import ProductContent
from pipy_harness.native.agent.messages import AgentUserMessage

from .context import ContextView
from .documents import DocFamily, define_doc_family
from .session_core import AsyncTx
from .submissions import RUN, doc_stored, retry_link

Tree = dict[str, Any]
# The provider text of an ordinary input with ``@path`` references, keyed by
# its submission: ``{"input": <stored text>, "text": <the text with
# its excerpts>}``. Written in the admission's commit; generation reads it
# for the run the input is placed in (``run_references``) and nothing else
# reads it, so no view, event or child shows it. A fork starts without it.
REFERENCE: DocFamily[object, Tree] = define_doc_family(
    "pipy.reference",
    1,
    "conversation",
    lambda _: {},
    "latest",
    "initial",
    checkpoint_when=lambda _value, _ops, _info: False,
)


async def store_reference(
    tx: AsyncTx, cid: int, sid: int, stored: str, text: str
) -> None:
    """Record admitted input ``sid``'s provider ``text`` (DE44t), once: a
    known request's resend keeps the record its admission wrote."""
    if doc_stored(tx, REFERENCE, cid, str(sid)):
        return
    record = await tx.doc(REFERENCE, conversation_id=cid, key=str(sid), seed=None)
    if not record:
        record.update({"input": stored, "text": text})


async def run_references(
    tx: AsyncTx, cid: int, task_id: int
) -> dict[int, tuple[str, str]]:
    """The provider texts of the inputs placed in generation ``task_id``'s
    run, a retry's the retried run's (DE44t), by entry: ``(stored text,
    text with excerpts)``. None without a run."""
    link = await retry_link(tx, cid, task_id)
    key = str(task_id if link is None else link["runId"])
    if not doc_stored(tx, RUN, cid, key):
        return {}
    run = await tx.doc(RUN, conversation_id=cid, key=key, seed=None)
    found: dict[int, tuple[str, str]] = {}
    for sid in run["inputs"]:
        if not doc_stored(tx, REFERENCE, cid, str(sid)):
            continue
        record = await tx.submission(sid)
        entry = None if record is None else record.to_tree().get("entry")
        value = cast(
            Tree,
            (await tx.doc(REFERENCE, conversation_id=cid, key=str(sid), seed=None))
            .snapshot()
            .thaw(),
        )
        if (
            type(entry) is not int
            or type(value.get("input")) is not str
            or type(value.get("text")) is not str
        ):
            raise ValueError("Invalid input reference")
        found[entry] = (value["input"], value["text"])
    return found


def referenced(
    view: ContextView, references: Mapping[int, tuple[str, str]]
) -> dict[int, AgentUserMessage]:
    """The request's form of each user message a referenced entry
    contributes as stored (DE44t): its text with the excerpts, as the
    ordinary loop sends its accepted message for every request of the turn.
    An edit that replaced the message keeps the edit's text."""
    sent: dict[int, AgentUserMessage] = {}
    for entry, contributed in zip(view.entries, view.contributions, strict=True):
        found = references.get(entry.id)
        if found is None:
            continue
        stored, text = found
        for message in contributed:
            if type(message) is AgentUserMessage and message.content.value == stored:
                sent[id(message)] = replace(message, content=ProductContent(text))
    return sent
