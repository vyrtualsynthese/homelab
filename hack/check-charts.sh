#!/usr/bin/env bash
# Every chart must pass `helm lint` and `helm template`: requirement 11 of
# docs/charts/README.md. No CI runs either, so this is the bulk gate.
#
# The lint and the template go through `hack/route_inventory.py check`, the same
# renderer the exposure check and the routes page use. It builds a chart's
# dependencies once in a cache (`~/.cache/homelab/chart-render`) against a private
# repo config, so the operator's helm settings stay untouched, and it writes the
# rendered manifest under the same default release (`doc`) every other check
# reads, so this step renders each chart once per run and they all reuse it.
#
#   hack/check-charts.sh                 # every chart
#   hack/check-charts.sh --only media    # charts whose path contains "media"
#   CHECK_CHARTS_JOBS=2 ...              # parallel chart workers (default 4)
#   HOMELAB_RENDER_CACHE=off ...         # build and render every time
#
# Dependency builds stay serialized by the renderer's cache lock; lint and
# template run in parallel across the chart workers.
#
# Exit: 0 clean, 1 a chart failed, 2 a dependency build failed.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HELM="${HELM:-helm}"
PYTHON="${PYTHON:-python3}"
RENDERER="$ROOT/hack/route_inventory.py"
export HELM
ONLY=""
JOBS="${CHECK_CHARTS_JOBS:-4}"

while [ $# -gt 0 ]; do
  case "$1" in
    --only) ONLY="${2:-}"; shift 2 ;;
    -h|--help) awk 'NR > 1 && /^#/ { print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

if ! [[ "$JOBS" =~ ^[1-9][0-9]*$ ]]; then
  echo "CHECK_CHARTS_JOBS must be a positive integer: $JOBS" >&2
  exit 2
fi

outdir="$(mktemp -d)"
cleanup() {
  rm -rf "$outdir"
}
trap cleanup EXIT

failed=0
unbuilt=0
checked=0

fail() {
  local rel="$1" step="$2" errfile="$3"
  echo "FAIL $rel ($step)"
  tail -5 "$errfile" | sed 's/^/    /'
  failed=1
}

charts=()
while IFS= read -r chart_yaml; do
  chart="$(dirname "$chart_yaml")"
  rel="${chart#"$ROOT"/}"
  if [ -n "$ONLY" ] && [[ "$rel" != *"$ONLY"* ]]; then
    continue
  fi
  charts+=("$chart_yaml")
done < <(find "$ROOT/cluster/helm" -name Chart.yaml | sort)

export ROOT PYTHON RENDERER outdir
if [ "${#charts[@]}" -gt 0 ]; then
  printf '%s\0' "${charts[@]}" | xargs -0 -P "$JOBS" -n 1 bash -c '
    chart_yaml="$1"
    chart="$(dirname "$chart_yaml")"
    rel="${chart#"$ROOT"/}"
    key="${rel//\//_}"
    "$PYTHON" "$RENDERER" check "$chart" >/dev/null 2>"$outdir/$key.err"
    echo $? > "$outdir/$key.status"
  ' _
fi

for chart_yaml in "${charts[@]}"; do
  chart="$(dirname "$chart_yaml")"
  rel="${chart#"$ROOT"/}"
  key="${rel//\//_}"
  errfile="$outdir/$key.err"
  status="$(cat "$outdir/$key.status" 2>/dev/null || echo 1)"
  case "$status" in
    0)
      checked=$((checked + 1))
      ;;
    3)
      echo "SKIP $rel (helm dependency build failed)" >&2
      unbuilt=1
      ;;
    *)
      fail "$rel" "$(head -n1 "$errfile")" "$errfile"
      ;;
  esac
done

echo "checked: $checked charts"
if [ "$unbuilt" -ne 0 ]; then
  echo "result: INCOMPLETE (a chart's dependencies could not be built)"
  exit 2
fi
if [ "$failed" -ne 0 ]; then
  echo "result: FAIL"
  exit 1
fi
echo "result: OK"
exit 0
