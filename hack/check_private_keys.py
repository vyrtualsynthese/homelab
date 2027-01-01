"""Fail when a tracked file carries a private key block.

The repository's rule is that a key never enters the tree (`docs/secrets.md`),
and `.gitignore` names `*.pub` and the secret file names but not `*.pem` or
`*.key`, so a combined certificate-and-key PEM copied into a chart or a fixture
commits silently. This is the whole-tree counterpart of the secret scan in
`hack/check_docs.py`, which reads `docs/` only.

The files read are the ones git tracks, and the exemptions are the secret
scan's own — `SKIP_DIRS` and `SKIP_PATHS` imported from `check_docs` — so an
agent plan or a test fixture may quote a key header without failing the gate.
A key is recognised by the text header its format writes (`TEXT_PATTERNS`): a
PEM or PGP armour block, an RFC 4716 SSH2 block, or a PuTTY `.ppk` file, each
matched whatever its case. A binary DER key writes no header, so it is
recognised by the bytes it opens with (`looks_like_der_private_key`). A
certificate block and a public key block stay clean: they carry the PEM armour
but never the `PRIVATE` word.

    hack/check_private_keys.py             # this checkout
    hack/check_private_keys.py --root DIR  # another one

Exit: 0 clean, 1 a private key block, 2 the root is not a git checkout.
"""

from __future__ import annotations

import argparse
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from check_docs import SKIP_DIRS, SKIP_PATHS  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]

# A private key's text header, one per format. PEM and PGP share the
# `-----BEGIN ... PRIVATE KEY...-----` shape (`PGP PRIVATE KEY BLOCK` fits it),
# RFC 4716 wraps it in four hyphens and spaces, and PuTTY writes a key-value
# line. `re.IGNORECASE` covers a header typed in lower case.
TEXT_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----", re.IGNORECASE),
    re.compile(r"---- BEGIN SSH2 (?:ENCRYPTED )?PRIVATE KEY ----", re.IGNORECASE),
    re.compile(r"^\s*PuTTY-User-Key-File-[23]:", re.IGNORECASE),
)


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


def _der_length(data: bytes, offset: int) -> tuple[int, int] | None:
    """The DER length at `offset`, and the offset just past it; None if it is malformed."""
    if offset >= len(data):
        return None
    first = data[offset]
    if first < 0x80:
        return first, offset + 1
    count = first & 0x7F
    if count == 0 or count > 4 or offset + 1 + count > len(data):
        return None
    return int.from_bytes(data[offset + 1 : offset + 1 + count], "big"), offset + 1 + count


def looks_like_der_private_key(data: bytes) -> bool:
    """A DER private key that opens the file: SEQUENCE, INTEGER version, then a key body.

    PKCS#8 and PKCS#1 write version 0, SEC1 writes 1; the element after the
    version is an AlgorithmIdentifier SEQUENCE (PKCS#8), an INTEGER modulus
    (PKCS#1) or an OCTET STRING (SEC1). A DER certificate or public key opens
    its outer SEQUENCE with a SEQUENCE instead of an INTEGER, and a PKCS#7/CMS
    SignedData or EnvelopedData — a `.p7b` bundle, say — opens with a SET after
    its version, so none of them match. A key that does not open the file (an
    encrypted PKCS#8, a PFX or JKS keystore, a key concatenated after a
    certificate) writes no such prefix and is not seen here.
    """
    if len(data) < 8 or data[0] != 0x30:
        return False
    parsed = _der_length(data, 1)
    if parsed is None:
        return False
    _, inner = parsed
    if not (
        inner + 4 <= len(data)
        and data[inner] == 0x02  # INTEGER tag
        and data[inner + 1] == 0x01  # one byte long
        and data[inner + 2] in (0x00, 0x01)  # the version
    ):
        return False
    # SEQUENCE (PKCS#8), INTEGER (PKCS#1) or OCTET STRING (SEC1) follows a key;
    # a SET follows a CMS container, so that is what this test excludes.
    return data[inner + 3] in (0x30, 0x02, 0x04)


def problems(root: pathlib.Path) -> list[str]:
    """Every tracked, non-exempt file with a private key block, one line each."""
    found: list[str] = []
    for relative in tracked_files(root):
        if exempt(relative):
            continue
        path = root / relative
        try:
            data = path.read_bytes()
        except OSError:
            continue
        text = data.decode("utf-8", "ignore")
        for number, line in enumerate(text.splitlines(), start=1):
            if any(pattern.search(line) for pattern in TEXT_PATTERNS):
                found.append(f"{relative}:{number}: private key block")
        if looks_like_der_private_key(data):
            found.append(f"{relative}: binary DER private key")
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
