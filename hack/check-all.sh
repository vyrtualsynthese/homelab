#!/usr/bin/env bash
# Run every local check at once, so the gate costs its slowest step instead of
# their sum.
#
#   hack/check-all.sh                  # every step
#   hack/check-all.sh --only docs      # one step (repeatable)
#   CHECK_ALL_JOBS=2 hack/check-all.sh # at most two steps at once (small CI boxes)
#   CHECK_ALL_KEEP_GOING=1 ...         # run every step even after one fails
#
# Progress is printed live: a `start` line when a step launches, each step's
# output prefixed with `[step]`, and an `ok`/`FAIL` line with its elapsed time
# the moment it finishes. The first failing step stops the other running steps
# and prints its log in full right away, so a crash surfaces in seconds instead
# of waiting for the slowest step. CHECK_ALL_KEEP_GOING=1 runs everything and
# reports every failure.
#
# Steps are scheduled longest first: pytest and charts launch together, and
# charts renders every manifest once for the checks that read it. Each step keeps
# its own exit status; a failing step's log is printed in full after the summary.
# The steps only read the tree, so they share it safely; every chart checker reads
# the manifests `charts` writes into `hack/route_inventory.py`'s cache, and those
# consumers wait for `charts` when it is part of the run.
#
# Exit: 0 every step passed, 1 a step failed, 2 a name given to --only is not a step.
set -uo pipefail

SELF="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ONLY=()
STEP_MODE=0

if [ "${1:-}" = "--step" ]; then
	# Internal entry point: one step in its own process group, streaming its
	# prefixed output and writing its status/end files for the parent.
	STEP_MODE=1
	STEP_NAME="${2:?}"
	STEP_LOG="${3:?}"
	STEP_STATUS="${4:?}"
	STEP_END="${5:?}"
else
	while [ $# -gt 0 ]; do
		case "$1" in
		--only)
			ONLY+=("${2:-}"); shift 2
			;;
		-h | --help)
			awk 'NR > 1 && /^#/ { print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"; exit 0
			;;
		*)
			echo "unknown argument: $1" >&2; exit 2
			;;
		esac
	done
fi

cd "$ROOT" || exit 1

export PYTHONUNBUFFERED=1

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
run_trivy_config() { python3 hack/check_security.py trivy-config; }
run_trivy_fs() { python3 hack/check_security.py trivy-fs; }
run_semgrep() { python3 hack/check_security.py semgrep; }
run_shellcheck() { python3 hack/check_lint.py shellcheck; }
run_yamllint() { python3 hack/check_lint.py yamllint; }
run_ansible_lint() { python3 hack/check_lint.py ansible-lint; }
run_ruff() { python3 hack/check_lint.py ruff; }
run_pytest() {
	if [ -n "${HOMELAB_PYTEST_PYTHON:-}" ]; then
		"$HOMELAB_PYTEST_PYTHON" -m pytest -v hack/tests
	else
		uv run --with-requirements hack/tests/requirements.txt python -m pytest -v hack/tests
	fi
}

if [ "$STEP_MODE" -eq 1 ]; then
	set -o pipefail
	"run_${STEP_NAME//-/_}" 2>&1 | tee "$STEP_LOG" | awk -v p="[$STEP_NAME] " '{ print p $0; fflush() }'
	status=${PIPESTATUS[0]}
	echo "$status" >"$STEP_STATUS"
	date +%s >"$STEP_END"
	exit "$status"
fi

STEPS=(pytest charts pod-labels chart-contract exposure traefik-refs docs app-version config-keys host-addresses private-keys api-removals trivy-config trivy-fs semgrep shellcheck yamllint ansible-lint ruff)
CHART_CONSUMERS=(pod-labels chart-contract exposure traefik-refs docs)

selected() {
	[ ${#ONLY[@]} -eq 0 ] && return 0
	local name
	for name in "${ONLY[@]}"; do
		[ "$name" = "$1" ] && return 0
	done
	return 1
}

for name in "${ONLY[@]}"; do
	if ! grep -qx "$name" <<<"$(printf '%s\n' "${STEPS[@]}")"; then
		echo "unknown step: $name (one of: ${STEPS[*]})" >&2
		exit 2
	fi
done

logs="$(mktemp -d)"
declare -A pid_step=()
declare -A active_pids=()
declare -A step_started=()
declare -A step_status=()
declare -A step_elapsed=()
LAUNCHED=()

stop_active() {
	[ "${#active_pids[@]}" -gt 0 ] || return 0
	local pid step
	local pids=("${!active_pids[@]}")
	for pid in "${pids[@]}"; do
		# Each step runs under setsid, so its pid is also its process group id and
		# killing the group takes its helm/pytest children with it.
		kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
	done
	for pid in "${pids[@]}"; do
		wait "$pid" 2>/dev/null || true
		step="${active_pids[$pid]:-}"
		[ -n "$step" ] || continue
		printf '[check-all] stop %-14s (another step failed)\n' "$step"
		step_status["$step"]="stopped"
		unset 'active_pids[$pid]' 'pid_step[$pid]'
	done
}

cleanup() {
	stop_active
	rm -rf "$logs"
}
trap cleanup EXIT

launch_step() {
	local step="$1"
	step_started["$step"]="$(date +%s)"
	LAUNCHED+=("$step")
	printf '[check-all] start %-14s\n' "$step"
	if command -v setsid >/dev/null 2>&1; then
		setsid bash "$SELF" --step "$step" "$logs/$step.log" "$logs/$step.status" "$logs/$step.end" &
	else
		bash "$SELF" --step "$step" "$logs/$step.log" "$logs/$step.status" "$logs/$step.end" &
	fi
	local pid=$!
	pid_step["$pid"]="$step"
	active_pids["$pid"]="$step"
}

reap_one() {
	local done_pid="" rc=0
	wait -n -p done_pid || rc=$?
	if [ -z "$done_pid" ]; then
		return 1
	fi
	local step="${pid_step[$done_pid]:-}"
	unset 'pid_step[$done_pid]' 'active_pids[$done_pid]'
	[ -n "$step" ] || return 0
	local elapsed=$(($(date +%s) - step_started["$step"]))
	step_status["$step"]="$rc"
	step_elapsed["$step"]="$elapsed"
	if [ "$step" = "charts" ]; then
		charts_done=1
	fi
	if [ "$rc" -eq 0 ]; then
		printf '[check-all] ok   %-14s %ss\n' "$step" "$elapsed"
	else
		printf '[check-all] FAIL %-14s %ss (exit %s)\n' "$step" "$elapsed" "$rc"
	fi
	return "$rc"
}

jobs="${CHECK_ALL_JOBS:-0}"
if ! [[ "$jobs" =~ ^[0-9]+$ ]]; then
	echo "CHECK_ALL_JOBS must be a non-negative integer: $jobs" >&2
	exit 2
fi
keep_going="${CHECK_ALL_KEEP_GOING:-0}"

to_start=()
for step in "${STEPS[@]}"; do
	selected "$step" && to_start+=("$step")
done
next=0
total=${#to_start[@]}

charts_selected=0
for step in "${to_start[@]}"; do
	[ "$step" = "charts" ] && charts_selected=1
done
charts_done=$((1 - charts_selected))

needs_charts() {
	local consumer
	for consumer in "${CHART_CONSUMERS[@]}"; do
		[ "$consumer" = "$1" ] && return 0
	done
	return 1
}

start_ready() {
	while [ "$next" -lt "$total" ]; do
		if [ "$jobs" -gt 0 ] && [ "${#active_pids[@]}" -ge "$jobs" ]; then
			return 0
		fi
		if [ "$charts_done" -eq 0 ] && needs_charts "${to_start[$next]}"; then
			return 0
		fi
		launch_step "${to_start[$next]}"
		next=$((next + 1))
	done
}

failed=0
start_ready
while [ "${#active_pids[@]}" -gt 0 ]; do
	rc=0
	reap_one || rc=$?
	if [ "$rc" -ne 0 ]; then
		failed=1
		if [ "$keep_going" != "1" ]; then
			stop_active
			break
		fi
	fi
	start_ready
done

for step in "${LAUNCHED[@]}"; do
	status="${step_status[$step]:-1}"
	elapsed="${step_elapsed[$step]:-0}"
	[ "$status" = "0" ] || failed=1
	if [ "$status" = "0" ]; then
		printf 'ok   %-14s %ss\n' "$step" "$elapsed"
	elif [ "$status" = "stopped" ]; then
		printf 'STOP %-14s\n' "$step"
	else
		printf 'FAIL %-14s %ss (exit %s)\n' "$step" "$elapsed" "$status"
	fi
done

for step in "${LAUNCHED[@]}"; do
	status="${step_status[$step]:-1}"
	[ "$status" = "0" ] && continue
	[ "$status" = "stopped" ] && continue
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
