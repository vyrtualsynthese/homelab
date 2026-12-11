"""Fail when a tracked file carries a private key block.

The repository's rule is that a key never enters the tree (`docs/secrets.md`),
and `.gitignore` names `*.pub` and the secret file names but not `*.pem` or
`*.key`, so a combined certificate-and-key PEM copied into a chart or a fixture
commits silently. This is the whole-tree counterpart of the secret scan in
`hack/check_docs.py`, which reads `docs/` only.

The files read are the ones git tracks, and the exemptions are the secret
scan's own — `SKIP_DIRS` and `SKIP_PATHS` imported from `check_docs` — so an
agent plan or a test fixture may quote a key header without failing the gate.
Only a `-----BEGIN ... PRIVATE KEY-----` header counts: a certificate block is
public and a public key block is public.

    hack/check_private_keys.py             # this checkout
    hack/check_private_keys.py --root DIR  # another one

Exit: 0 clean, 1 a private key block, 2 the root is not a git checkout.
"""

from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from check_docs import PEM_RE, SKIP_DIRS, SKIP_PATHS  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]


def tracked_files(root: pathlib.Path) -> list[str]:
    """Every path git tracks under `root`, relative and POSIX-separated."""
    listed = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"],
        capture_output=True,
    )
    if listed.returncode != 0:
        raise RuntimeError(listed.stderr.decode("utf-8", "replace").strip() or "git ls-files failed")
    return [name for name in listed.stdout.decode("utf-8", "surrogateescape").split("\0") if name]


def exempt(relative: str) -> bool:
    """The secret scan's exclusions, applied to a tracked path."""
    if any(part in SKIP_DIRS for part in relative.split("/")):
        return True
    return any(relative.startswith(prefix) for prefix in SKIP_PATHS)


def problems(root: pathlib.Path) -> list[str]:
    """Every tracked, non-exempt file with a private key block, one line each."""
    found: list[str] = []
    for relative in tracked_files(root):
        if exempt(relative):
            continue
        path = root / relative
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if PEM_RE.search(line):
                found.append(f"{relative}:{number}: private key block")
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=str(ROOT), help="repository root")
    args = parser.parse_args(argv)
    try:
        found = problems(pathlib.Path(args.root).resolve())
    except RuntimeError as error:
        print(f"cannot read the tracked files: {error}", file=sys.stderr)
        return 2
    for line in found:
        print(line)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
