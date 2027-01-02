#!/usr/bin/env bash
# Run every local check at once, so the gate costs its slowest step instead of
# their sum.
#
#   hack/check-all.sh                  # every step
#   hack/check-all.sh --only docs      # one step (repeatable)
#   CHECK_ALL_JOBS=2 hack/check-all.sh # at most two steps at once (small CI boxes)
#
# Steps: charts, pod-labels, chart-contract, docs, exposure, traefik-refs, app-version,
# config-keys, host-addresses, private-keys, api-removals, pytest. Each keeps its own exit status; a failing step's log is
# printed in full after the summary. The steps only read the tree, so they share
# it safely; the three chart renderers also share `hack/route_inventory.py`'s cache.
#
# Exit: 0 every step passed, 1 a step failed, 2 a name given to --only is not a step.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ONLY=()

while [ $# -gt 0 ]; do
  case "$1" in
    --only) ONLY+=("${2:-}"); shift 2 ;;
    -h|--help) awk 'NR > 1 && /^#/ { print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

cd "$ROOT"

run_charts() { hack/check-charts.sh; }
run_pod_labels() { hack/check-pod-labels.sh; }
run_chart_contract() { hack/check-chart-contract.sh; }
run_docs() { hack/check-docs.sh; }
run_exposure() { hack/check-exposure.sh; }
run_traefik_refs() { hack/check-traefik-refs.sh; }
run_app_version() { hack/check-app-version.sh; }
run_config_keys() { hack/check-config-keys.sh; }
run_host_addresses() { python3 hack/check_host_addresses.py; }
run_private_keys() { hack/check-private-keys.sh; }
run_api_removals() { hack/check-api-removals.sh; }
run_pytest() {
  uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests
}

STEPS=(charts pod-labels chart-contract docs exposure traefik-refs app-version config-keys host-addresses private-keys api-removals pytest)

selected() {
  [ ${#ONLY[@]} -eq 0 ] && return 0
  local name
  for name in "${ONLY[@]}"; do
    [ "$name" = "$1" ] && return 0
  done
  return 1
}

for name in "${ONLY[@]}"; do
  if ! printf '%s\n' "${STEPS[@]}" | grep -qx "$name"; then
    echo "unknown step: $name (one of: ${STEPS[*]})" >&2
    exit 2
  fi
done

logs="$(mktemp -d)"
trap 'rm -rf "$logs"' EXIT

names=()
pids=()
starts=()
start_step() {
  local step="$1"
  # Each step writes its own log and its own exit status and finish time, so
  # concurrent output never interleaves and the report can time each one.
  (
    "run_${step//-/_}"
    echo "$?" >"$logs/$step.status"
    date +%s >"$logs/$step.end"
  ) >"$logs/$step.log" 2>&1 &
  names+=("$step")
  pids+=("$!")
  starts+=("$(date +%s)")
}

jobs="${CHECK_ALL_JOBS:-0}"
if ! [[ "$jobs" =~ ^[0-9]+$ ]]; then
  echo "CHECK_ALL_JOBS must be a non-negative integer: $jobs" >&2
  exit 2
fi

if [ "$jobs" -gt 0 ]; then
  running=0
  for step in "${STEPS[@]}"; do
    selected "$step" || continue
    start_step "$step"
    running=$((running + 1))
    if [ "$running" -ge "$jobs" ]; then
      wait -n 2>/dev/null || true
      running=$((running - 1))
    fi
  done
  wait
else
  for step in "${STEPS[@]}"; do
    selected "$step" || continue
    start_step "$step"
  done
  for pid in "${pids[@]}"; do
    wait "$pid"
  done
fi

failed=0
for index in "${!names[@]}"; do
  step="${names[$index]}"
  status="$(cat "$logs/$step.status")"
  elapsed=$(($(cat "$logs/$step.end") - starts[index]))
  [ "$status" -eq 0 ] || failed=1
  if [ "$status" -eq 0 ]; then
    printf 'ok   %-14s %ss\n' "$step" "$elapsed"
  else
    printf 'FAIL %-14s %ss (exit %s)\n' "$step" "$elapsed" "$status"
  fi
done

for step in "${names[@]}"; do
  [ "$(cat "$logs/$step.status")" -eq 0 ] && continue
  echo
  echo "---- $step: a failing step's log, in full"
  cat "$logs/$step.log"
done

echo
if [ "$failed" -ne 0 ]; then
  echo "result: FAIL"
  exit 1
fi
echo "result: OK"
exit 0
