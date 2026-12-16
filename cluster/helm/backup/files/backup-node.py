#!/usr/bin/env python3
"""Run one node's backup: optional RCON guard, stage SQLite copies, restic, release saves.

The old shape ran prepare.py as an init container and restic in the main container. That
could not hold an RCON save lock across both or guarantee the release after a failed restic.
This one process owns the whole sequence and always runs the post hook in a finally block.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys

import prepare
from rcon_hook import RconError, RconHook


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", required=True, help="rows.json rendered by the chart")
    parser.add_argument("--staging", required=True, help="writable staging directory")
    parser.add_argument("--root", action="append", default=[], help="local-path root, repeatable")
    parser.add_argument("--host-path", action="append", default=[], help="host path to include, repeatable")
    args = parser.parse_args(argv)

    missing = [
        name
        for name in ("RESTIC_REPOSITORY", "RESTIC_PASSWORD", "STREAM", "NODE")
        if not os.environ.get(name)
    ]
    if missing:
        print(f"backup-node: missing environment: {', '.join(missing)}", file=sys.stderr)
        return 1

    try:
        hook = RconHook.from_env()
    except RconError as exc:
        print(f"rcon-hook: {exc}", file=sys.stderr)
        return 1

    prepare_args = ["--rows", args.rows, "--staging", args.staging]
    for root in args.root:
        prepare_args.extend(["--root", root])
    for host_path in args.host_path:
        prepare_args.extend(["--host-path", host_path])

    rc = 1
    try:
        if hook is not None:
            try:
                hook.pre()
            except RconError as exc:
                print(f"rcon-hook: {exc}", file=sys.stderr)
                return 1
        rc = prepare.main(prepare_args) or 0
        if rc == 0:
            node = os.environ["NODE"]
            stream = os.environ["STREAM"]
            command = [
                "restic",
                "backup",
                "--retry-lock",
                "2h",
                "--host",
                node,
                "--tag",
                f"stream={stream}",
                "--tag",
                f"node={node}",
                "--exclude-file",
                os.path.join(args.staging, "exclude.txt"),
                "--files-from-verbatim",
                os.path.join(args.staging, "restic-paths.txt"),
            ]
            rc = subprocess.run(command, check=False).returncode
    finally:
        if hook is not None:
            try:
                hook.post()
            except RconError as exc:
                print(f"rcon-hook: save-on failed after snapshot: {exc}", file=sys.stderr)
                rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
