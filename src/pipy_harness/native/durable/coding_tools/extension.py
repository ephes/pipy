"""Pi ``createCodingTools``: the ``coding-tools`` extension (DE33g).

Ported from Pi durable 1.5.0 (pin ``f9a26365``) ``src/tools/index.ts``. The
extension holds ``read``, ``write``, ``edit`` and ``bash`` as executable
registry tools (DE24e1); ``powershell`` is installed separately, as Pi's
``createPowerShellTool()`` is, through :func:`coding_tool`. Nothing installs
the extension automatically: a host installs it into an agent's registry
(``Registry.install(create_coding_tools())``), and a product session created
or opened with that agent source captures the tools into its catalog
(DE24e2b). The durable product's built-in catalog stays the native tools.

Each tool's registration is:

* implementation ``pi.coding.<tool>``;
* revision ``sha256:`` of its declaration (description, input and output
  schema, ``tool_adapters.declaration_revision``), so a tool whose
  declaration changes, such as ``read`` with an image processor (its
  description then lists BMP), gets another revision, and an interrupted
  call of the old one is never run as the new one;
* replay ``unsafe`` (Pi's default; no coding tool is replay-safe);
* Pi's output limits (DE33f): ``read``, ``write`` and ``edit`` keep the head
  of their output, ``bash`` and ``powershell`` declare ``retain: "tail"``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..registry import Extension
from ..tool_adapters import declaration_revision
from ..tool_execution import ToolRegistration
from ..tool_output_values import OutputLimits
from ..tool_resolution import executable_tool
from ..tool_subject import file_path
from .bash import create_bash_tool
from .file_tools import create_edit_tool, create_write_tool
from .read import create_read_tool

if TYPE_CHECKING:
    from pipy_harness.native.tools.base import ToolPort

    from ..generation_agent import DurableTool
    from .image_processor import ImageProcessor
    from .read import ModelLookup

CODING_TOOLS = "coding-tools"
IMPLEMENTATION_PREFIX = "pi.coding."
HEAD_LIMITS = OutputLimits(pi=True)
TAIL_LIMITS = OutputLimits(retain="tail", pi=True)
SHELL_TOOLS = frozenset({"bash", "powershell"})


def coding_tool(port: ToolPort) -> DurableTool:
    """One coding tool's port (``create_read_tool()``, ...,
    ``create_powershell_tool()``) as an executable registry tool with the
    registration described above."""

    name = port.definition.name
    registration = ToolRegistration(
        port,
        IMPLEMENTATION_PREFIX + name,
        declaration_revision(port.definition),
        "unsafe",
        TAIL_LIMITS if name in SHELL_TOOLS else HEAD_LIMITS,
        subject=file_path if name in ("write", "edit") else None,
    )
    return executable_tool(registration)


def create_coding_tools(
    images: ImageProcessor | None = None, *, models: ModelLookup | None = None
) -> Extension[DurableTool]:
    """Pi ``createCodingTools({images})``: ``read``, ``write``, ``edit``
    and ``bash`` in the extension ``coding-tools``. ``images`` prepares the
    images ``read`` returns (``pillow_images()``); ``models`` resolves the
    agent's model for ``read`` (default: the built-in catalog)."""

    ports = (
        create_read_tool(images, models),
        create_write_tool(),
        create_edit_tool(),
        create_bash_tool(),
    )
    return Extension(CODING_TOOLS, tools=tuple(coding_tool(port) for port in ports))


__all__ = [
    "CODING_TOOLS",
    "HEAD_LIMITS",
    "IMPLEMENTATION_PREFIX",
    "TAIL_LIMITS",
    "coding_tool",
    "create_coding_tools",
]
