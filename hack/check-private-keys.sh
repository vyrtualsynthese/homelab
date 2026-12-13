#!/usr/bin/env bash
# Every tracked file must carry no private key block.
#
# The rule is that a key never enters the tree (docs/secrets.md), and .gitignore
# names *.pub but not *.pem or *.key: a combined certificate-and-key PEM copied
# into a chart or a fixture commits silently. This reads the files git tracks
# and fails on a private key, whatever its format writes: a PEM or PGP armour
# block (lower case included), an RFC 4716 SSH2 block, a PuTTY .ppk line, or the
# bytes a binary DER key opens with. The exemptions are the documentation secret
# scan's own (agent plans and the test fixtures).
#
#   hack/check-private-keys.sh                 # this checkout
#   hack/check-private-keys.sh --self-test     # the checker's unit tests
#
# Exit: 0 clean, 1 a private key block, 2 the root is not a git checkout.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

case "${1:-}" in
  --self-test)
    exec python3 -m unittest discover -s "$ROOT/hack/tests" -p 'test_check_private_keys.py' -v ;;
  -h|--help)
    awk 'NR > 1 && /^#/ { print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"; exit 0 ;;
esac

exec python3 "$ROOT/hack/check_private_keys.py" "$@"
