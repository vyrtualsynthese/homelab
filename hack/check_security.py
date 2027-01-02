#!/usr/bin/env python3
"""Run one security scanner over this repository.

The lens is the scanner and mode:

  python3 hack/check_security.py trivy-config
  python3 hack/check_security.py trivy-fs
  python3 hack/check_security.py semgrep

Trivy misconfiguration findings gate on CRITICAL only: the raw tree carries
hundreds of LOW/MEDIUM/HIGH findings whose triage belongs on the board, not in
a pull request check. Trivy fs scans for vulnerable dependencies and secrets.
Semgrep runs the `p/default` ruleset and gates on ERROR findings. Results stay
in the log and the commit status; there is no SARIF upload.

Both scanners skip the CI workspace `.ci/` (the shared toolchain and render
cache, not repository source). Trivy config also skips the historical Traefik
release snapshot, as the exposure check does, and reads `.trivyignore.yaml`;
Semgrep reads `.semgrepignore`. `--root` points the same check at a throwaway
tree, which the unit tests use to seed findings.

Exit: 0 clean, 1 findings or scanner failure, 2 missing tool or unknown lens.
"""

from __future__ import annotations

import argparse
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
LENSES = ("trivy-config", "trivy-fs", "semgrep")


def command(lens: str, root: pathlib.Path) -> list[str]:
    """The command for `lens` in `root`, without reading the environment."""
    if lens == "trivy-config":
        args = [
            "trivy",
            "config",
            "--exit-code",
            "1",
            "--severity",
            "CRITICAL",
            "--skip-dirs",
            ".ci",
            "--skip-dirs",
            "cluster/infrastructure/traefik/snapshot",
            "--skip-version-check",
            "--quiet",
        ]
        ignore = root / ".trivyignore.yaml"
        if ignore.is_file():
            args += ["--ignorefile", str(ignore)]
        return [*args, "."]

    if lens == "trivy-fs":
        args = [
            "trivy",
            "fs",
            "--exit-code",
            "1",
            "--scanners",
            "vuln,secret",
            "--skip-dirs",
            ".ci",
            "--skip-version-check",
            "--no-progress",
        ]
        ignore = root / ".trivyignore.yaml"
        if ignore.is_file():
            args += ["--ignorefile", str(ignore)]
        return [*args, "."]

    if lens == "semgrep":
        return [
            "semgrep",
            "scan",
            "--config",
            "p/default",
            "--metrics",
            "off",
            "--disable-version-check",
            "--quiet",
            "--severity",
            "ERROR",
            "--error",
            ".",
        ]

    raise ValueError(f"unknown lens: {lens}")


def run(args: list[str], cwd: pathlib.Path) -> int:
    print("+ " + " ".join(args), flush=True)
    return subprocess.run(args, cwd=cwd, check=False).returncode


def check(root: pathlib.Path, lens: str) -> int:
    if lens not in LENSES:
        print(f"unknown lens: {lens} (one of: {' '.join(LENSES)})", file=sys.stderr)
        return 2
    tool = "trivy" if lens.startswith("trivy") else "semgrep"
    if shutil.which(tool) is None:
        print(
            f"{tool} is not installed; install the pinned version from .woodpecker.yml",
            file=sys.stderr,
        )
        return 2
    return run(command(lens, root), cwd=root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("lens", choices=LENSES)
    parser.add_argument("--root", type=pathlib.Path, default=ROOT)
    args = parser.parse_args(argv)
    return check(args.root.resolve(), args.lens)


if __name__ == "__main__":
    sys.exit(main())
