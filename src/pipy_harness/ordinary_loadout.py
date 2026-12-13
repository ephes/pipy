"""The ordinary loadout beside ``tool_search`` and durable code mode (DE44zj).

DE44zb presents the ordinary loadout once, at the binding, over the tools
the ordinary selection declares. Two corners need more:

* Beside ``tool_search`` with tools to load, the ordinary loop presents the
  loadout again whenever a load changes the declared tools (a new
  capability value, Pi ``_applyToolLoadout``). :class:`RoundPresentation`
  computes what the ordinary capability value presents once the run's
  loaded tools are active, over the ordinary composition the selection
  built; the durable generation asks it in each prepare
  (``AgentSource.present``), so the request it saves carries the
  presentation of its round. A committed request is never presented again:
  a retry, a resend after a crash and a recovery send the saved request.
* Beside durable code mode, the ordinary loadout merges the built-in
  ``codemode``'s presentation with the presenters' in declaration order.
  :func:`codemode_presentation` runs that merge over the ordinary
  composition with the built-in ``codemode`` registered and declared, as
  the ordinary session has it once code mode is installed, with
  ``codemode``'s own changes reduced to what durable code mode (Pi
  durable's) shows: a tool's own description where the ordinary one would
  carry its ``Codemode:`` lines (the DE38c1 description difference), and
  the hidden declarations of ``codemode.mode: "only"``. A presenter that
  changes ``codemode`` itself (its description or its declaration) is not
  presented: durable code mode keeps Pi durable's description and section.
"""

from __future__ import annotations

import threading
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from pipy_harness.native.tools.loadout import ToolLoadout, ToolLoadoutChanges

if TYPE_CHECKING:
    from pipy_harness.native.tool_capabilities import (
        NativeToolCapabilities,
        ToolCapabilityState,
    )
    from pipy_harness.native.tools.loadout import PrepareToolLoadout

CODEMODE = "codemode"
# What durable code mode's own description is mapped to in the merge, so a
# presenter that redescribes ``codemode`` is told apart.
_OWN = "\x00pipy-durable-codemode\x00"

# A round's presentation: each declared tool's description, by name, and
# the declared tools requests leave out.
Presentation = tuple[Mapping[str, str], frozenset[str]]


@dataclass(frozen=True, slots=True)
class _Scriptless:
    """The built-in ``codemode``'s loadout as durable code mode shows it: a
    declared tool keeps its own description where the ordinary one appends
    its ``Codemode:`` lines, ``codemode`` keeps durable code mode's own
    (:data:`_OWN`), the hidden declarations stay."""

    loadout: PrepareToolLoadout

    def __call__(self, loadout: ToolLoadout) -> ToolLoadoutChanges:
        changes = self.loadout(loadout)
        own = {tool.name: tool.description for tool in loadout.declared_tools}
        return ToolLoadoutChanges(
            {
                name: _OWN if name == CODEMODE else own.get(name, text)
                for name, text in changes.descriptions.items()
            },
            changes.hidden_declarations,
        )


def codemode_presentation(
    capabilities: NativeToolCapabilities,
    state: ToolCapabilityState,
    loadout: PrepareToolLoadout,
) -> Presentation | None:
    """What the ordinary loadout presents once the built-in ``codemode`` is
    registered and declared beside ``state``'s tools, with ``codemode``'s
    own changes as durable code mode shows them (:class:`_Scriptless`);
    ``None`` when a presenter changes ``codemode`` itself."""
    from pipy_harness.native.tool_capabilities import (
        NativeToolCapabilitySnapshot,
        _active_names,
        _merged_registry,
    )
    from pipy_harness.native.tools.codemode import CodemodeTool

    builtin = {**state.builtin_registry, CODEMODE: CodemodeTool()}
    coded = replace(
        state,
        builtin_registry=builtin,
        registry=_merged_registry(
            builtin, state.extension_registry, state.mcp_registry
        ),
        active_tool_names=_active_names(state) | {CODEMODE},
        selection_initialized=True,
        codemode_loadout=_Scriptless(loadout),
    )
    snapshot = NativeToolCapabilitySnapshot(capabilities, coded)
    shown = {d.name: d.description for d in snapshot.definitions()}
    hidden = snapshot.hidden_declarations()
    if shown.get(CODEMODE) != _OWN or CODEMODE in hidden:
        return None
    del shown[CODEMODE]
    return shown, hidden


class RoundPresentation:
    """What the ordinary loadout presents in a round whose offered tools
    include tools ``tool_search`` loaded (DE44zj): the ordinary capability
    value with those tools activated, as its ``load_tools`` activates them.
    Each set of loaded tools is presented once per binding; a failing
    presenter changes nothing and is reported once, as in the ordinary
    session."""

    def __init__(
        self,
        capabilities: NativeToolCapabilities,
        state: ToolCapabilityState,
        loadable: Collection[str],
    ) -> None:
        self._capabilities = capabilities
        self._state = state
        self._loadable = frozenset(loadable)
        self._lock = threading.Lock()
        self._found: dict[frozenset[str], Presentation] = {}

    def __call__(self, offered: tuple[str, ...]) -> Presentation:
        """The presentation of a request offering ``offered``: every tool
        the ordinary request of that round declares, by name, and the ones
        it leaves out. Only tools the run offers are declared, so a
        presenter its catalog does not bind (a recovered run's older
        catalog, say) never runs; a loaded tool is declared as
        ``tool_search``'s load declares it."""
        from pipy_harness.native.tool_capabilities import (
            NativeToolCapabilitySnapshot,
            _active_names,
        )

        names = frozenset(offered)
        start = _active_names(self._state)
        active = (start & names) | (names & self._loadable)
        with self._lock:
            found = self._found.get(active)
        if found is not None:
            return found
        state: Any = self._state
        if active != start:
            state = replace(state, active_tool_names=active, selection_initialized=True)
        snapshot = NativeToolCapabilitySnapshot(self._capabilities, state)
        presented: Presentation = (
            {d.name: d.description for d in snapshot.definitions()},
            snapshot.hidden_declarations(),
        )
        with self._lock:
            return self._found.setdefault(active, presented)


__all__ = ["Presentation", "RoundPresentation", "codemode_presentation"]
