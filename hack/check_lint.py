#!/usr/bin/env python3
"""Run one language linter over this repository's tracked files.

The lens is the command-line name of the tool:

  python3 hack/check_lint.py shellcheck
  python3 hack/check_lint.py yamllint
  python3 hack/check_lint.py ansible-lint
  python3 hack/check_lint.py actionlint
  python3 hack/check_lint.py ruff

Each lens keeps its own configuration at the repository root
(`.shellcheckrc`, `.yamllint.yml`, `ruff.toml`). `--root` points the same
check at a throwaway checkout, which the unit tests use to seed violations.

Exit: 0 clean, 1 findings or tool failure, 2 missing tool or unknown lens.
"""

from __future__ import annotations

import argparse
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
LENSES = ("shellcheck", "yamllint", "ansible-lint", "actionlint", "ruff")


def tracked(root: pathlib.Path, *pathspecs: str) -> list[str]:
    """The files git tracks in `root` matching the pathspecs."""
    done = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--", *pathspecs],
        check=True,
        capture_output=True,
    )
    return [name for name in done.stdout.decode("utf-8").split("\0") if name]


def run(args: list[str], cwd: pathlib.Path) -> int:
    print("+ " + " ".join(args), flush=True)
    return subprocess.run(args, cwd=cwd, check=False).returncode


def lint(root: pathlib.Path, lens: str) -> int:
    if lens not in LENSES:
        print(f"unknown lens: {lens} (one of: {' '.join(LENSES)})", file=sys.stderr)
        return 2
    if shutil.which(lens) is None:
        print(
            f"{lens} is not installed; install the pinned version from .woodpecker.yml",
            file=sys.stderr,
        )
        return 2

    if lens == "shellcheck":
        files = tracked(root, "*.sh", ":!:hack/fixtures/**")
        if not files:
            return 0
        cmd = ["shellcheck"]
        rcfile = root / ".shellcheckrc"
        if rcfile.is_file():
            cmd.append(f"--rcfile={rcfile}")
        return run([*cmd, *files], cwd=root)

    if lens == "yamllint":
        files = tracked(root, "*.yml", "*.yaml")
        if not files:
            return 0
        cmd = ["yamllint"]
        config = root / ".yamllint.yml"
        if config.is_file():
            cmd += ["-c", str(config)]
        return run([*cmd, *files], cwd=root)

    if lens == "ansible-lint":
        workdir = root / "ansible"
        if not workdir.is_dir():
            return 0
        return run(["ansible-lint"], cwd=workdir)

    if lens == "actionlint":
        if not (root / ".github/workflows").is_dir():
            return 0
        return run(["actionlint"], cwd=root)

    if lens == "ruff":
        workdir = root / "hack"
        if not workdir.is_dir():
            return 0
        # --no-cache: CI's checkout is read-only to the gate user.
        cmd = ["ruff", "check", "--no-cache"]
        config = root / "ruff.toml"
        if config.is_file():
            cmd += ["--config", str(config)]
        return run([*cmd, "hack"], cwd=root)

    return 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("lens", choices=LENSES)
    parser.add_argument("--root", type=pathlib.Path, default=ROOT)
    args = parser.parse_args(argv)
    return lint(args.root.resolve(), args.lens)


if __name__ == "__main__":
    sys.exit(main())
