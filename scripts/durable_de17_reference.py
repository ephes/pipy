"""Replay one DE17 preparation program in the verified Pi reference snapshot."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

import durable_pi_comparison as reference

PROGRAMS = ("clock", "poll-clock", "wake", "retry")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("program", choices=PROGRAMS)
    parser.add_argument("reference", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    folder, output = args.reference.resolve(), args.output.resolve()
    snapshot = folder / "snapshot"
    config = reference.manifest()
    reference.acceptance.attest_reference(reference, folder, config)
    output.mkdir(mode=0o700)
    env = reference.child_env(output)
    version = reference.run(["node", "--version"], snapshot, output, "node", env)
    if version.decode().strip() != config["runtime"]["node"]:
        raise ValueError("Node version differs from verified reference")
    name = f"de17-{args.program}"
    driver = "de17-attempts" if args.program in ("poll-clock", "retry") else name
    program = Path(__file__).with_name("durable_reference") / "cases" / f"{driver}.mts"
    with NamedTemporaryFile(dir=snapshot, suffix=".mts") as copy:
        copy.write(program.read_bytes())
        copy.flush()
        reference.run(
            [
                "node",
                "--import",
                str(snapshot / reference.RESOLVER),
                copy.name,
                str(output),
                args.program,
            ],
            snapshot,
            output,
            name,
            env,
        )
    fixture = reference.FIXTURES / f"{name}.json"
    observed = reference.load(output / "trace.json")
    expected = reference.load(fixture)
    return int(
        json.dumps(observed, sort_keys=True) != json.dumps(expected, sort_keys=True)
    )


if __name__ == "__main__":
    sys.exit(main())
