#!/usr/bin/env bash
# Every Traefik Middleware or TLSOption referenced in namespace kube-system must
# exist in the repository: rendered by a chart, or hand-applied from
# cluster/infrastructure/traefik. A renamed or deleted object otherwise leaves a
# route pointing at nothing with every local check green.
#
#   hack/check-traefik-refs.sh                  # every chart and raw manifest
#   hack/check-traefik-refs.sh --only sonarr    # charts whose path contains the string
#   hack/check-traefik-refs.sh --self-test      # the checker's unit tests
#
# Exit: 0 clean, 1 a reference has no definition, 2 a chart could not be rendered.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

case "${1:-}" in
  --self-test)
    exec python3 -m unittest discover -s "$ROOT/hack/tests" -p 'test_check_traefik_refs.py' -v ;;
  -h|--help)
    sed -n '2,10p' "${BASH_SOURCE[0]}"; exit 0 ;;
esac

exec python3 "$ROOT/hack/check_traefik_refs.py" --root "$ROOT" "$@"
