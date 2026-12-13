#!/usr/bin/env bash
# Every chart must pass `helm lint` and `helm template`: requirement 11 of
# docs/charts/README.md. No CI runs either, so this is the bulk gate.
#
# The lint and the template go through `hack/route_inventory.py check`, the same
# renderer the exposure check and the routes page use. It builds a chart's
# dependencies once in a cache (`~/.cache/homelab/chart-render`) against a private
# repo config, so the operator's helm settings stay untouched and the other two
# checks reuse the build.
#
#   hack/check-charts.sh                 # every chart
#   hack/check-charts.sh --only media    # charts whose path contains "media"
#   HOMELAB_RENDER_CACHE=off ...         # build and render every time
#
# Exit: 0 clean, 1 a chart failed, 2 a dependency build failed.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HELM="${HELM:-helm}"
PYTHON="${PYTHON:-python3}"
RENDERER="$ROOT/hack/route_inventory.py"
export HELM
ONLY=""

while [ $# -gt 0 ]; do
  case "$1" in
    --only) ONLY="${2:-}"; shift 2 ;;
    -h|--help) awk 'NR > 1 && /^#/ { print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

tmpdirs=()
cleanup() {
  for dir in "${tmpdirs[@]}"; do rm -rf "$dir"; done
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

while IFS= read -r chart_yaml; do
  chart="$(dirname "$chart_yaml")"
  rel="${chart#"$ROOT"/}"
  if [ -n "$ONLY" ] && [[ "$rel" != *"$ONLY"* ]]; then
    continue
  fi

  errfile="$(mktemp)"
  tmpdirs+=("$errfile")
  "$PYTHON" "$RENDERER" check "$chart" --release test >/dev/null 2>"$errfile"
  status=$?
  case "$status" in
    0)
      checked=$((checked + 1))
      continue
      ;;
    3)
      echo "SKIP $rel (helm dependency build failed)" >&2
      unbuilt=1
      continue
      ;;
    *)
      fail "$rel" "$(head -n1 "$errfile")" "$errfile"
      continue
      ;;
  esac
done < <(find "$ROOT/cluster/helm" -name Chart.yaml | sort)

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
