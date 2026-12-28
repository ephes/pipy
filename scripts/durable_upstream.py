#!/usr/bin/env python3
"""Show how far pipy durable is behind the newest published Pi release.

Prints the release the comparison runner executes (the pin), the release the
current bridge ports (the target) and the newest ``vX.Y.Z`` tag on GitHub. With
a Pi checkout that has the tags (``--pi-source``, default ``~/src/pi-mono``) it
adds what changed in ``packages/durable``. Nothing is fetched into the checkout
and nothing is written.

Exit codes: 0 the target is the newest release, 1 a newer one exists, 2 the
releases could not be read. A manual check, not part of ``just check`` or CI.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

RUNNER = Path(__file__).with_name("durable_pi_comparison.py")
# The release docs/specs/2026-12-28-durable-release-1.12-bridge.md ports.
TARGET = "v1.12.0"
REMOTE = "https://github.com/earendil-works/pi.git"
_TAG = re.compile(r"([0-9a-f]{40})\s+refs/tags/(v\d+\.\d+\.\d+)(\^\{\})?")


def version(tag: str) -> tuple[int, ...]:
    return tuple(int(part) for part in tag[1:].split("."))


def releases(listing: str) -> dict[str, str]:
    """Release tag to commit, from ``git ls-remote --tags`` output. Of an
    annotated tag the peeled line (``^{}``) names the commit."""
    found: dict[str, str] = {}
    for line in listing.splitlines():
        match = _TAG.fullmatch(line.strip())
        if match and (match[3] or match[2] not in found):
            found[match[2]] = match[1]
    return found


def pinned(tags: Mapping[str, str], runner: str) -> str:
    """The release tag of the commit the comparison runner names as ``PIN``."""
    match = re.search(r'^PIN = "([0-9a-f]{40})"$', runner, re.MULTILINE)
    for tag, commit in tags.items():
        if match and commit == match[1]:
            return tag
    raise ValueError("the comparison runner's PIN is no release")


def newest(tags: Mapping[str, str]) -> str:
    return max(tags, key=version)


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True, timeout=60
    ).stdout


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--pi-source", type=Path, default=Path.home() / "src" / "pi-mono"
    )
    args = parser.parse_args(argv)
    try:
        tags = releases(_git("ls-remote", "--tags", REMOTE))
        latest = newest(tags)
        pin = pinned(tags, RUNNER.read_text(encoding="utf-8"))
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        print(f"Could not read Pi's releases: {error}", file=sys.stderr)
        return 2
    behind = sorted((t for t in tags if version(t) > version(TARGET)), key=version)
    print(f"Compared against (pin): {pin}")
    print(f"Ported from (target):   {TARGET}")
    print(f"Newest Pi release:      {latest} ({tags[latest][:12]})")
    if behind:
        print(f"Not in the bridge yet:  {', '.join(behind)}")
    for old in dict.fromkeys((pin, TARGET)):
        if version(old) >= version(latest):
            continue
        try:
            stat = _git(
                *("-C", str(args.pi_source), "diff", "--shortstat"),
                *(old, latest, "--", "packages/durable"),
            ).strip()
        except (OSError, subprocess.SubprocessError):
            print(f"No diff: {args.pi_source} lacks {old} or {latest} (git fetch).")
            break
        print(f"{old}..{latest} in packages/durable: {stat or 'no change'}")
    return 1 if behind else 0


if __name__ == "__main__":
    raise SystemExit(main())
