#!/usr/bin/env bash
# Every non-public Traefik route must carry the lan-only middleware.
#
# The home router forwards 80 and 443 to the cluster, and Traefik chooses a route
# by the Host header alone, so a route answers the internet whether or not its
# hostname resolves publicly. This checker renders every chart, reads the routes,
# and reports the ones that are not gated.
#
#   hack/check-exposure.sh                 # every chart
#   hack/check-exposure.sh --only media    # charts whose path contains "media"
#   hack/check-exposure.sh --self-test     # the parser's unit tests
#
# Exit: 0 clean, 1 violations, 2 some charts could not be rendered.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CHECKER="$ROOT/hack/check_exposure.py"
RENDERER="$ROOT/hack/route_inventory.py"
HELM="${HELM:-helm}"
ONLY=""
SELF_TEST=0

while [ $# -gt 0 ]; do
  case "$1" in
    --self-test) SELF_TEST=1; shift ;;
    --only) ONLY="${2:-}"; shift 2 ;;
    -h|--help) awk 'NR > 1 && /^#/ { print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [ "$SELF_TEST" = 1 ]; then
  python3 -m unittest discover -s "$ROOT/hack/tests" -v
  exit $?
fi

violations=0
skipped=0
routes=0
l4_routes=0
tmpdirs=()

cleanup() {
  for dir in "${tmpdirs[@]}"; do rm -rf "$dir"; done
}
trap cleanup EXIT

render() {
  # One renderer, shared with `hack/gen_docs.py`, so the page and this count cannot
  # disagree. It builds dependencies in a private copy and returns 3 when that fails.
  HELM="$HELM" python3 "$RENDERER" render "$1"
}

while IFS= read -r chart_yaml; do
  chart="$(dirname "$chart_yaml")"
  rel="${chart#"$ROOT"/}"
  if [ -n "$ONLY" ] && [[ "$rel" != *"$ONLY"* ]]; then
    continue
  fi

  errfile="$(mktemp)"
  tmpdirs+=("$errfile")
  rendered="$(render "$chart" 2>"$errfile")"
  status=$?
  if [ $status -eq 3 ]; then
    echo "SKIP $rel (helm dependency build failed)" >&2
    skipped=1
    continue
  elif [ $status -ne 0 ]; then
    echo "FAIL $rel (helm template failed)" >&2
    tail -5 "$errfile" >&2
    violations=1
    continue
  fi
  # helm writes warnings to stderr; they are not part of the rendered manifest.
  if [ -s "$errfile" ]; then
    grep -v '^level=INFO' "$errfile" >&2 || true
  fi

  # One checker invocation for the manifest counts, the manifest violations and
  # the values violations, so a chart costs one Python start instead of three.
  # The counts go through the checker's own dispatcher: an object is counted
  # exactly when `route_kind` routes it to a check, so a mis-versioned route
  # cannot inflate it. The parser reads YAML, so CRLF templates need no strip.
  values_args=()
  [ -f "$chart/values.yaml" ] && values_args=(--values "$chart/values.yaml")
  report="$(printf '%s\n' "$rendered" | python3 "$CHECKER" --report "${values_args[@]}" -)"
  if [ -z "$report" ]; then
    echo "FAIL $rel (the rendered manifest could not be read)"
    violations=1
    continue
  fi
  first=1
  while IFS= read -r line; do
    if [ "$first" -eq 1 ]; then
      read -r count l4 <<< "$line"
      routes=$((routes + count))
      l4_routes=$((l4_routes + l4))
      first=0
      continue
    fi
    printf '%s: %s\n' "$rel" "$line"
    violations=1
  done <<< "$report"

  # A chart that renders nothing passes vacuously; say so, so a missing route is visible.
  if [ "$l4" -gt 0 ]; then
    printf '%-52s %s routes, %s L4\n' "$rel" "$count" "$l4"
  else
    printf '%-52s %s routes\n' "$rel" "$count"
  fi
done < <(find "$ROOT/cluster/helm" -name Chart.yaml | sort)

# Charts that exist only as values for an external chart have no Chart.yaml, so they
# render nothing here. Their route lives in an annotation; check it as text.
while IFS= read -r values; do
  dir="$(dirname "$values")"
  [ -f "$dir/Chart.yaml" ] && continue
  rel="${dir#"$ROOT"/}"
  if [ -n "$ONLY" ] && [[ "$rel" != *"$ONLY"* ]]; then
    continue
  fi
  grep -qE '^[[:space:]]*[^[:space:]#].*router\.middlewares' "$values" || continue
  if ! grep -q 'kube-system-lan-only@kubernetescrd' "$values"; then
    echo "$rel: values.yaml: router.middlewares does not include kube-system-lan-only@kubernetescrd"
    violations=1
  fi
  printf '%-52s static (values-only)\n' "$rel"
done < <(find "$ROOT/cluster/helm" -name values.yaml | sort)

# cluster/argocd is CRLF by contract; an LF rewrite is a whole-file diff.
if [ -z "$ONLY" ]; then
  while IFS= read -r file; do
    if [[ "$(file "$ROOT/$file")" != *CRLF* ]]; then
      echo "$file: expected CRLF line endings"
      violations=1
    fi
  done < <(cd "$ROOT" && git ls-files 'cluster/argocd/**')
fi

echo "checked: $routes routes, $l4_routes L4 routes"
if [ $skipped -ne 0 ]; then
  echo "result: INCOMPLETE (a chart could not be rendered)"
  exit 2
fi
if [ $violations -ne 0 ]; then
  echo "result: FAIL"
  exit 1
fi
echo "result: OK"
exit 0
