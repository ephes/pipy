"""Run-owned immutable catalog values; the original header stays authoritative."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, cast

from pipy_harness.native.agent.request import AgentProviderRequestSnapshot
from pipy_harness.native.tools.base import ToolDefinition

from .canonical_codec import decode_canonical
from .codec import OwnedJson
from .documents import Doc, define_doc
from .execution_support import ExecutionSupport
from .tool_values import (
    _model_declaration,
    declaration,
    declares_alike,
    refuse,
    same_tool,
)

Tree = dict[str, Any]
HEADER: Doc[Tree] = define_doc(
    "pipy.product.binding",
    1,
    "session",
    lambda: {},
    checkpoint_when=lambda _value, _ops, _info: False,
)


def _identity(header: object) -> Tree:
    if type(header) is not dict:
        refuse()
    # submit() fills these admission pointers after an empty session is created,
    # and a product fork (DE30f) rebinds the conversation and clears them; a
    # catalog checks the live header's conversation instead (``validate``).
    # Every other header field remains part of the immutable run binding. The
    # product binding still validates the complete header and initial graph.
    return {
        name: value
        for name, value in header.items()
        if name
        not in {
            "conversation",
            "initial_entry",
            "initial_generation",
            "initial_request_id",
            "latest_generation",
            # The DE13e storage-format marker is validated by the opener,
            # outside the catalog, so a drained owner can still resume.
            "verification",
        }
    }


def _kept(saved: Tree, live: Tree) -> bool:
    """Whether a run bound to the ``saved`` support row runs the tool as
    ``live`` binds it: the same row, except that ``live`` may admit a
    round's presented description the saved one did not (DE44zj: a
    per-round presenter installed since; the run keeps its saved
    requests). A presentation the live row no longer admits is a change."""
    plain = {k: v for k, v in live.items() if k != "presented"}
    if saved.get("presented") is True:
        plain["presented"] = live.get("presented")
    return OwnedJson(plain) == OwnedJson(saved)


def _without(descriptor: Tree, names: tuple[str, ...]) -> Tree:
    return {k: v for k, v in descriptor.items() if k not in names}


@dataclass(frozen=True, slots=True)
class RecoveryCatalog:
    identity: OwnedJson
    current: OwnedJson
    # DE44p: the ordinary binding recovers a run unchanged under a catalog
    # with more tools; an explicit session's catalog must stay the same.
    widening: bool = False

    @classmethod
    def capture(
        cls, header: Tree, current: Tree, widening: bool = False
    ) -> RecoveryCatalog:
        saved = ExecutionSupport(header["tools"]).to_tree()
        actual = ExecutionSupport(current).to_tree()
        if (
            saved["family"] != "model_tool"
            or actual["family"] != "model_tool"
            or saved["workspace"] != actual["workspace"]
        ):
            refuse()
        for catalog in (saved, actual):
            for name, row in catalog["tools"].items():
                definition = decode_canonical(row["advertised"])
                _model_declaration(definition)
                declaration(row["descriptor"])
                if type(definition) is not ToolDefinition or definition.name != name:
                    refuse()
        return cls(OwnedJson(_identity(header)), OwnedJson(actual), widening)

    @property
    def unchanged(self) -> bool:
        return OwnedJson(cast(Tree, self.identity.thaw())["tools"]) == self.current

    @property
    def covers(self) -> bool:
        """Whether a run bound to the saved catalog recovers unchanged: the
        current catalog has every saved tool as saved and, unless
        ``widening``, nothing more."""
        if not self.widening:
            return self.unchanged
        saved = cast(Tree, self.identity.thaw())["tools"]
        current = cast(Tree, self.current.thaw())
        return saved["workspace"] == current["workspace"] and all(
            name in current["tools"] and _kept(row, current["tools"][name])
            for name, row in saved["tools"].items()
        )

    def same(self, name: str) -> bool:
        """Whether the saved catalog's tool ``name`` is in the current one
        exactly as saved (declaration, implementation and revision)."""
        saved = cast(Tree, self.identity.thaw())["tools"]["tools"]
        current = cast(Tree, self.current.thaw())["tools"]
        return name in saved and name in current and _kept(saved[name], current[name])

    def validate(self, actual: object, cid: int) -> Tree:
        if OwnedJson(_identity(actual)) != self.identity:
            refuse()
        # Only the bound conversation runs product generations.
        if cast(Tree, actual)["conversation"] != cid:
            refuse()
        return cast(Tree, self.identity.thaw())

    def row(self, name: str) -> Tree | None:
        """The saved catalog's support row of the tool ``name``."""
        saved = cast(Tree, self.identity.thaw())["tools"]["tools"]
        return cast(Tree | None, saved.get(name))

    def validate_intent(self, final: Tree, name: str, *, woken: bool = False) -> None:
        """Refuse an intent the saved catalog did not declare. ``woken``: a
        call that woke from a park recorded the revision and replay policy
        the tool had then, which may be newer (B31)."""
        free = ("revision", "replay") if woken else ()
        saved = cast(Tree, self.identity.thaw())["tools"]
        registered = saved["tools"].get(name)
        if (
            registered is None
            or not registered["supported"]
            or saved["workspace"] != final["workspace"]
            or OwnedJson(_without(registered["descriptor"], free))
            != OwnedJson(_without(final["definition"], free))
        ):
            refuse()

    def next_snapshot(
        self, actual: object, cid: int, snapshot: AgentProviderRequestSnapshot
    ) -> AgentProviderRequestSnapshot:
        saved = self.validate(actual, cid)["tools"]
        current = cast(Tree, self.current.thaw())
        if str(snapshot.request.cwd) != saved["workspace"]:
            refuse()
        chosen = []
        seen: set[str] = set()
        for offered in snapshot.request.available_tools:
            original = saved["tools"].get(offered.name)
            if (
                offered.name in seen
                or original is None
                or not same_tool(offered, original)
            ):
                refuse()
            seen.add(offered.name)
            live = current["tools"].get(offered.name)
            # A description presented by a catalog neither the run's nor
            # the live one presents with is a changed declaration: not
            # offered for the rest of the run (DE44p, DE44zj).
            if (
                live is not None
                and live["supported"]
                and _kept(original, live)
                and declares_alike(offered, original, live)
            ):
                chosen.append(offered)
        # The normal path keeps the actual saved snapshot and members. This
        # comparison form never becomes a replacement persisted declaration.
        if self.covers and len(chosen) == len(seen):
            return snapshot
        names = tuple(tool.name for tool in chosen)
        hidden = tuple(
            dict.fromkeys(
                (
                    *snapshot.request.hidden_tool_names,
                    *(
                        tool.name
                        for tool in snapshot.request.available_tools
                        if tool.name not in names
                    ),
                )
            )
        )
        return replace(
            snapshot,
            request=replace(
                snapshot.request,
                available_tools=tuple(chosen),
                hidden_tool_names=hidden,
            ),
            advertised_tool_names=names,
        )
