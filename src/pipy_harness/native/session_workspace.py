"""Which workspace a session directory and its sessions belong to."""

from __future__ import annotations

import os
from pathlib import Path


def encode_cwd_dir_name(cwd: Path) -> str:
    """Encode ``cwd`` into a safe directory name, matching Pi's shape.

    Pi uses ``--<cwd with separators replaced by '-'>--``. We resolve the path
    and replace path separators and colons with ``-`` so the encoded name is a
    single filesystem-safe component.
    """

    resolved = str(cwd)
    # Drop a single leading separator, then replace separators / colons.
    trimmed = resolved.lstrip("/\\")
    safe = trimmed.replace("/", "-").replace("\\", "-").replace(":", "-")
    return f"--{safe}--"


def in_colliding_workspace(recorded: str, workspace: Path) -> bool:
    """Whether a session in ``workspace``'s directory belongs to another one.

    :func:`encode_cwd_dir_name` gives ``foo/bar`` and ``foo-bar`` one name, so
    the ``cwd`` a session recorded decides. A session of a workspace with a
    differently encoded name got here on purpose (a linked directory, a copied
    file) and stays local, as does one without a recorded ``cwd``.
    """

    if not recorded or Path(recorded) == workspace:
        return False
    if encode_cwd_dir_name(Path(recorded)) != encode_cwd_dir_name(workspace):
        return False
    return Path(os.path.realpath(recorded)) != workspace
