#!/usr/bin/env bash
# Rendered objects must carry the standard app labels and a meaningful readiness
# probe: requirement 9 and requirement 13 of docs/charts/README.md.
#
# The check reads every chart's rendered manifest through hack/route_inventory.py,
# so it shares the dependency build and cache with the other chart checks. It
# checks the chart's own templates (`<chart-name>/templates/`), skips Helm test
# hooks and batch workloads, and accepts a documented readiness exception in the
# chart README:
#
#   <!-- chart-contract: readiness exempt — <reason> -->
#
#   hack/check-chart-contract.sh                   # every chart
#   hack/check-chart-contract.sh --only dashy      # charts whose path contains the string
#   hack/check-chart-contract.sh --self-test       # the checker's unit tests
#
# Exit: 0 clean, 1 violations, 2 a chart could not be rendered.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

case "${1:-}" in
  --self-test)
    exec python3 -m unittest discover -s "$ROOT/hack/tests" -p 'test_check_chart_contract.py' -v ;;
  -h|--help)
    awk 'NR > 1 && /^#/ { print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"; exit 0 ;;
esac

exec python3 "$ROOT/hack/check_chart_contract.py" --root "$ROOT" "$@"
