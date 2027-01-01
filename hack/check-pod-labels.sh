#!/usr/bin/env bash
# Every pod template must carry non-empty metadata.labels, and its keys must sit
# under metadata: a labels block written at the wrong indent renders, is pruned
# by the API server, and leaves the Application OutOfSync forever. Requirement 9
# of docs/charts/README.md, checked on the manifest `hack/check-charts.sh`
# already renders.
#
#   hack/check-pod-labels.sh                  # every chart
#   hack/check-pod-labels.sh --only renovate  # charts whose path contains the string
#
# Exit: 0 clean, 1 a pod template is wrong, 2 a chart could not be rendered.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

case "${1:-}" in
  -h|--help)
    sed -n '2,11p' "${BASH_SOURCE[0]}"; exit 0 ;;
esac

exec python3 "$ROOT/hack/check_pod_labels.py" --root "$ROOT" "$@"
