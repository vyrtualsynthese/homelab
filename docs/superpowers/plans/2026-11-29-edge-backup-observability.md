# Edge backup observability Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The edge Pis publish their nightly backup's state as Prometheus metrics and its journal to Loki, so a stopped stream is named on its alert card and readable without SSH.

**Architecture:** A new installed script on each Pi keeps a small key/value state file and renders `/var/lib/node-exporter/textfile/pi_backup.prom` atomically; two systemd hooks feed it (`ExecStopPost` after each run, a 15-minute timer for the timer's own state). The same script pushes the journal to Loki, whose chart gains an IP-restricted push route for the two Pis. One Grafana rule alerts on it and the existing relay opens the card.

**Tech Stack:** Bash (the ansible host script and its pytest fixture harness), Helm (wrapper chart, Traefik CRDs `traefik.io/v1alpha1`), Prometheus/Loki via Grafana, the Grafana provisioning API.

**Spec:** `docs/superpowers/specs/2026-11-29-edge-backup-observability-design.md`

## Global Constraints

- Series written, exact names: `pi_backup_last_run_timestamp_seconds`, `pi_backup_last_exit_code`, `pi_backup_last_success_timestamp_seconds`, `pi_backup_timer_enabled`, `pi_backup_timer_active`, `pi_backup_timer_next_elapse_timestamp_seconds`. No `host` label: the scrape job (`rbp0`, `rbp1`) already carries it, as the wg-vpn families do.
- Files, exact paths: script `/usr/local/lib/hosts-pi/pi-backup-state`, state `/var/lib/hosts-pi/pi-backup.state`, metrics `/var/lib/node-exporter/textfile/pi_backup.prom`, package-log `/var/lib/hosts-pi/last-run.log`, install log `/var/lib/hosts-pi/monitor.log`, CA `/usr/local/share/ca-certificates/ashulab-internal-ca.crt`.
- Thresholds and sizes, exact: staleness 93600 s (26 h); state timer `OnCalendar=*:0/15`; `logs` batches 400 lines per push; `report` sends the last 200 journal lines.
- Loki endpoint: `https://loki.kub.internal/loki/api/v1/push`; stream labels `{job="pi-diagnostics", host="<host>"}`; CA verification mandatory (`--cacert "$CA"`), no `--insecure`.
- Push route allows exactly `192.168.1.22/32` and `192.168.1.38/32`, carries `kube-system-lan-only@kubernetescrd`, and must not carry `authentik-forwardauth`.
- Every privileged action is skipped when `PI_ROOT` is set, in the style of `ensure_snapshot`: print `… not touched under PI_ROOT` and return 0.
- Shell additions follow the file's existing shapes: `desired_*()` heredocs, `write_abs`, `CHANGED`/`CHANGED_THIS_WRITE`, `cmd_<verb>` + a case arm in `main()`.
- Python tests use the existing `hack/tests/test_pi_script.py` helpers (`run()`, `_pi_fixture`); no new harness file.

## Review Focus

- A host whose `pi-backup.service` has never run: `seed` must write a usable file, not fail on an empty `ExecMainExitTimestamp`.
- A run killed by a signal: `EXIT_STATUS` may be empty or `143`; `record` must write a non-zero code and not crash.
- Loki unreachable, CA absent, or a 500: `logs` must still print the whole bundle and say why the push failed; `report` must never change the backup unit's result.
- A journal line over 256 KiB or carrying invalid UTF-8: the push must not abort the rest of the batch.
- Two runs overlapping (manual plus timer): the state file and the metrics file must never be observed half-written.

---

### Task 1: The state script — state file, metrics renderer, `record` and `timer`

**Files:**
- Modify: `ansible/pi/hosts-pi.sh` (constants near line 149; new `desired_backup_state()` beside `desired_backup_service`; `cmd_render` arm)
- Test: `hack/tests/test_pi_script.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `desired_backup_state()` — prints the script body, no arguments. The script's CLI: `pi-backup-state record EXIT_STATUS FINISHED_EPOCH`, `pi-backup-state timer ENABLED ACTIVE NEXT_EPOCH`, `pi-backup-state seed`. It honours `PI_ROOT` for every path, and `PI_RENDER_ONLY` unset.

- [ ] **Step 1: Write the failing test**

```python
def test_the_state_script_records_a_failed_run_without_moving_the_success(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    out = run("monitor", "rbp0", root=root)
    assert out.returncode == 0, out.stderr
    script = root / "usr/local/lib/hosts-pi/pi-backup-state"

    env = {"PI_ROOT": str(root)}
    subprocess.run([str(script), "record", "0", "1700000000"], env={**os.environ, **env}, check=True)
    subprocess.run([str(script), "record", "1", "1700003600"], env={**os.environ, **env}, check=True)

    prom = (root / "var/lib/node-exporter/textfile/pi_backup.prom").read_text()
    assert "pi_backup_last_run_timestamp_seconds 1700003600" in prom
    assert "pi_backup_last_exit_code 1" in prom
    assert "pi_backup_last_success_timestamp_seconds 1700000000" in prom
    assert not list((root / "var/lib/node-exporter/textfile").glob("*.tmp"))


def test_the_state_script_keeps_the_timer_series_when_a_run_is_recorded(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    run("monitor", "rbp0", root=root)
    script = root / "usr/local/lib/hosts-pi/pi-backup-state"
    env = {**os.environ, "PI_ROOT": str(root)}

    subprocess.run([str(script), "timer", "1", "0", "1700007200"], env=env, check=True)
    subprocess.run([str(script), "record", "0", "1700003600"], env=env, check=True)

    prom = (root / "var/lib/node-exporter/textfile/pi_backup.prom").read_text()
    assert "pi_backup_timer_enabled 1" in prom
    assert "pi_backup_timer_active 0" in prom
    assert "pi_backup_timer_next_elapse_timestamp_seconds 1700007200" in prom
    assert "pi_backup_last_success_timestamp_seconds 1700003600" in prom


def test_record_treats_a_run_with_no_reported_status_as_a_failure(tmp_path):
    """systemd leaves EXIT_STATUS empty for a run killed by a signal, and a
    unit that never ran reports no timestamp at all."""
    root = tmp_path / "pi"
    _pi_fixture(root)
    run("monitor", "rbp0", root=root)
    script = root / "usr/local/lib/hosts-pi/pi-backup-state"
    env = {**os.environ, "PI_ROOT": str(root)}
    subprocess.run([str(script), "record", "0", "1700000000"], env=env, check=True)
    subprocess.run([str(script), "record", "", ""], env=env, check=True)

    prom = (root / "var/lib/node-exporter/textfile/pi_backup.prom").read_text()
    assert "pi_backup_last_exit_code 1" in prom
    assert "pi_backup_last_success_timestamp_seconds 1700000000" in prom
    assert not re.search(r"^pi_backup_last_run_timestamp_seconds\s*$", prom, re.M)


def test_seed_says_it_reads_no_systemd_under_pi_root(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    run("monitor", "rbp0", root=root)
    script = root / "usr/local/lib/hosts-pi/pi-backup-state"
    out = subprocess.run([str(script), "seed"], env={**os.environ, "PI_ROOT": str(root)},
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert "systemd: not read under PI_ROOT" in out.stdout
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_pi_script.py -k "state_script or reads_no_systemd" -v`
Expected: FAIL — `monitor` is not a verb (`usage` on stderr, returncode 2).

- [ ] **Step 3: Implement the constants and `desired_backup_state()`**

Add beside `TEXTFILE_DIR` (line ~149):

```bash
BACKUP_STATE_SCRIPT="/usr/local/lib/hosts-pi/pi-backup-state"
BACKUP_STATE_FILE="/var/lib/hosts-pi/pi-backup.state"
LOKI_PUSH_URL="https://loki.kub.internal/loki/api/v1/push"
INTERNAL_CA="/usr/local/share/ca-certificates/ashulab-internal-ca.crt"
```

The script derives its own `PROM_FILE` from `TEXTFILE_DIR`; the main script does not need a second copy of that path.

`desired_backup_state()` prints a `#!/usr/bin/env bash` script with `set -euo pipefail` and: `ROOT="${PI_ROOT:-}"`, the four paths derived from `ROOT`, a `set_key KEY VALUE` that rewrites `${STATE}.tmp` from the existing state with that key replaced then renames it, a `render` that writes `${PROM}.tmp` (fixed series order, `# HELP`/`# TYPE` for each, missing keys 0) then renames it, `cmd_record` (`last_run`, `last_exit_code`; also `last_success` when the code is `0`) — an empty or non-numeric status is recorded as `1`, and an empty timestamp as `date +%s`, so a signal-killed run never reads as a success; `cmd_timer` (enabled 1 when the argument is `enabled` or `enabled-runtime`, active 1 when `active`, the epoch as given), and `cmd_seed` that prints `systemd: not read under PI_ROOT` and returns 0 when `ROOT` is non-empty, and otherwise reads `systemctl show pi-backup.service -p ExecMainStatus -p ExecMainExitTimestamp --timestamp=unix`, skips the run fields when the timestamp is empty (a unit that never ran), and otherwise calls `record`; then reads `systemctl show pi-backup.timer -p UnitFileState -p ActiveState -p NextElapseUSecRealtime` and calls `timer` with the usec value divided by 1000000. Dispatch on `$1` with a `usage` fallback.

- [ ] **Step 4: Add the `monitor` arm that writes the script**

`cmd_monitor "$host"` (no `--ca` yet) writes the script with `write_abs "$ROOT$BACKUP_STATE_SCRIPT" "$(desired_backup_state)"`, `chmod 0555`, `chown root:root` when not under `PI_ROOT`, echoes `state: wrote $BACKUP_STATE_SCRIPT` on change, and runs `"$ROOT$BACKUP_STATE_SCRIPT" seed` only when `ROOT` is empty. It ends by printing `changed=$CHANGED`, the line every other verb prints. Give `monitor` its own arm in `main()` (one host, optional `--ca PATH`), rather than reusing `stream|prune`, because of the flag. Also add the script to `cmd_render` so `render` prints it.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_pi_script.py -k "state_script or reads_no_systemd" -v`
Expected: 3 passed.

- [ ] **Step 6: Commit**

```bash
git add ansible/pi/hosts-pi.sh hack/tests/test_pi_script.py
git commit -m "🚀 feat(edge): publish the backup unit's last run as metrics"
```

---

### Task 2: The two units, the `ExecStopPost` hooks, and `monitor` as the installer

**Files:**
- Modify: `ansible/pi/hosts-pi.sh` (constants, `desired_backup_service`, new `desired_backup_state_service`, `desired_backup_state_timer`, `cmd_monitor`, `verify`)
- Test: `hack/tests/test_pi_script.py`

**Interfaces:**
- Consumes: `desired_backup_state()` and the script CLI from Task 1.
- Produces: `desired_backup_state_service()` / `desired_backup_state_timer()` (no arguments, print the unit); `cmd_monitor host [--ca PATH]`; `pi-backup.service` gains `ExecStopPost=-/usr/local/lib/hosts-pi/pi-backup-state record "$EXIT_STATUS" "$(date +%s)"` as its first stop hook.

- [ ] **Step 1: Write the failing tests**

```python
def test_monitor_writes_the_state_units_and_leaves_the_host_alone(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    out = run("monitor", "rbp0", root=root)
    assert out.returncode == 0, out.stderr
    unit = (root / "etc/systemd/system/pi-backup-state.service").read_text()
    assert "ExecStart=/usr/local/lib/hosts-pi/pi-backup-state seed" in unit
    timer = (root / "etc/systemd/system/pi-backup-state.timer").read_text()
    assert "OnCalendar=*:0/15" in timer
    assert "systemd: not touched under PI_ROOT" in out.stdout
    assert not (root / "usr/local/share/ca-certificates").exists()


def test_monitor_is_idempotent(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("monitor", "rbp0", root=root).returncode == 0
    first = (root / "etc/systemd/system/pi-backup.service").read_text()
    out = run("monitor", "rbp0", root=root)
    assert out.returncode == 0, out.stderr
    assert (root / "etc/systemd/system/pi-backup.service").read_text() == first
    assert "changed=0" in out.stdout


def test_the_backup_unit_records_its_result_before_the_job_ends(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    run("monitor", "rbp0", root=root)
    unit = (root / "etc/systemd/system/pi-backup.service").read_text()
    assert 'ExecStopPost=-/usr/local/lib/hosts-pi/pi-backup-state record' in unit
    assert unit.index("ExecStopPost=") > unit.index("ExecStart=")


def test_monitor_installs_the_ca_it_is_handed(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    ca = tmp_path / "local-ca.pem"
    ca.write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n")
    out = run("monitor", "rbp0", "--ca", str(ca), root=root)
    assert out.returncode == 0, out.stderr
    installed = root / "usr/local/share/ca-certificates/ashulab-internal-ca.crt"
    assert installed.read_text() == ca.read_text()
    assert "ca: not refreshed under PI_ROOT" in out.stdout
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_pi_script.py -k "monitor or backup_unit_records" -v`
Expected: FAIL on the first assertion (`pi-backup-state.service` missing).

- [ ] **Step 3: Implement the units and extend the service**

`desired_backup_service` gains, after `ExecStart=`:

```
ExecStopPost=-/usr/local/lib/hosts-pi/pi-backup-state record "$EXIT_STATUS" "$(date +%s)"
```

and `After=network-online.target` plus `Wants=network-online.target` in `[Unit]` (the stop hook talks to Loki through `report`, added in Task 3). `desired_backup_state_service()` is a oneshot running `seed`; `desired_backup_state_timer()` is `OnCalendar=*:0/15`, `Persistent=true`, `WantedBy=timers.target`, with a comment naming why 15 minutes.

- [ ] **Step 4: Implement `cmd_monitor` fully**

Order: print the prior state to stdout **and** append it to `$ROOT/var/lib/hosts-pi/monitor.log` when not under `PI_ROOT` (`systemctl is-enabled pi-backup.timer`, `systemctl list-timers --all 'pi-backup*' --no-pager`, `systemctl show pi-backup.service -p ExecMainStatus -p ExecMainExitTimestamp`), then write the four files (state script, state service, state timer, `pi-backup.service`), then the CA (from `--ca`, else `$ROOT$CERT_DIR/local-ca.pem` when present), then, when `ROOT` is empty: `systemctl daemon-reload`, `systemctl enable --now pi-backup-state.timer`, `systemctl enable --now pi-backup.timer`, and `seed`. Print `systemd: not touched under PI_ROOT` and `ca: not refreshed under PI_ROOT` in the guarded branches, so the tests above pass. Parse `--ca PATH` in the `main()` arm; an unknown extra argument is `usage`.

- [ ] **Step 5: Extend `verify`**

In the unit loop add `pi-backup-state.service` and `pi-backup-state.timer` to the four named units and their `case`, compare `$ROOT$BACKUP_STATE_SCRIPT` against `desired_backup_state`, add `pi-backup-state.timer` to the enabled-timer loop, and add a check that `$ROOT$INTERNAL_CA` exists with a `MISSING … the internal root; run monitor --ca` line.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_pi_script.py -v`
Expected: the whole file passes except the pre-existing `test_setup_hands_the_pihole_leaf_to_the_panel_account`, which fails on `develop` already (record it, do not fix it here).

- [ ] **Step 7: Commit**

```bash
git add ansible/pi/hosts-pi.sh hack/tests/test_pi_script.py
git commit -m "🚀 feat(edge): install the backup state timer and record every run"
```

---

### Task 3: `logs` — the on-demand bundle, and `report` — the automatic one

**Files:**
- Modify: `ansible/pi/hosts-pi.sh` (`desired_backup_state()` gains `report`; new `cmd_logs`, `push_bundle`, `collect_bundle`)
- Test: `hack/tests/test_pi_script.py`

**Interfaces:**
- Consumes: Task 1's script, Task 2's `monitor`.
- Produces: `cmd_logs host`; the script's `report` subcommand (reads `SERVICE_RESULT` from the environment); `push_bundle host` reading lines on stdin and using `${PI_CURL:-curl}`.

- [ ] **Step 1: Write the failing tests**

```python
def _export_ready(root, tmp_path):
    """Install the units and a stand-in root, the way the host would receive it."""
    root.mkdir(parents=True, exist_ok=True)
    ca = tmp_path / "local-ca.pem"
    ca.write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n")
    out = run("monitor", "rbp0", "--ca", str(ca), root=root)
    assert out.returncode == 0, out.stderr
    (root / "var/lib/hosts-pi").mkdir(parents=True, exist_ok=True)


def test_logs_pushes_the_bundle_with_the_host_label(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    _export_ready(root, tmp_path)
    (root / "var/lib/hosts-pi/last-run.log").write_text("error: restic lock held\n")
    recorder = tmp_path / "curl"
    out_file = tmp_path / "bodies.jsonl"
    recorder.write_text(f'#!/bin/sh\ncat >> {out_file}\necho >> {out_file}\n')
    recorder.chmod(0o755)

    out = run("logs", "rbp0", root=root, env={"PI_CURL": str(recorder)})
    assert out.returncode == 0, out.stderr
    bodies = out_file.read_text()
    assert '"job":"pi-diagnostics"' in bodies
    assert '"host":"rbp0"' in bodies
    assert "restic lock held" in bodies
    assert "exported" in out.stdout


def test_logs_batches_at_four_hundred_lines(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    _export_ready(root, tmp_path)
    (root / "var/lib/hosts-pi/last-run.log").write_text("".join(f"line {i}\n" for i in range(900)))
    recorder = tmp_path / "curl"
    calls = tmp_path / "calls"
    recorder.write_text(f'#!/bin/sh\ncat >> /dev/null\necho x >> {calls}\n')
    recorder.chmod(0o755)

    out = run("logs", "rbp0", root=root, env={"PI_CURL": str(recorder)})
    assert out.returncode == 0, out.stderr
    assert calls.read_text().count("x") == 3


def test_logs_survives_a_line_over_the_loki_limit_and_invalid_utf8(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    _export_ready(root, tmp_path)
    (root / "var/lib/hosts-pi/last-run.log").write_bytes(b"x" * 300000 + b"\nerror: \xff\xfe\n")
    recorder = tmp_path / "curl"
    bodies = tmp_path / "bodies.jsonl"
    recorder.write_text(f'#!/bin/sh\ncat >> {bodies}\necho >> {bodies}\n')
    recorder.chmod(0o755)

    out = run("logs", "rbp0", root=root, env={"PI_CURL": str(recorder)})
    assert out.returncode == 0, out.stderr
    payload = bodies.read_text()
    assert len(payload) > 0
    assert "error: " in payload  # the short line after the long one survived


def test_logs_refuses_to_push_without_the_internal_root(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    assert run("monitor", "rbp0", root=root).returncode == 0
    out = run("logs", "rbp0", root=root, env={"PI_CURL": "/bin/false"})
    assert out.returncode == 1
    assert "ca: missing" in out.stderr


def test_logs_prints_the_bundle_when_the_push_fails(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    _export_ready(root, tmp_path)
    (root / "var/lib/hosts-pi/last-run.log").write_text("error: access denied\n")
    failing = tmp_path / "curl"
    failing.write_text("#!/bin/sh\ncat >/dev/null\nexit 22\n")
    failing.chmod(0o755)

    out = run("logs", "rbp0", root=root, env={"PI_CURL": str(failing)})
    assert out.returncode == 1
    assert "error: access denied" in out.stdout
    assert "export failed" in out.stderr


def test_report_does_nothing_when_the_run_succeeded(tmp_path):
    root = tmp_path / "pi"
    _pi_fixture(root)
    _export_ready(root, tmp_path)
    recorder = tmp_path / "curl"
    calls = tmp_path / "calls"
    recorder.write_text(f'#!/bin/sh\ncat >/dev/null\necho x >> {calls}\n')
    recorder.chmod(0o755)
    script = root / "usr/local/lib/hosts-pi/pi-backup-state"
    env = {**os.environ, "PI_ROOT": str(root), "PI_CURL": str(recorder),
           "SERVICE_RESULT": "success"}
    out = subprocess.run([str(script), "report"], env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert not calls.exists()
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_pi_script.py -k "logs_ or report_does" -v`
Expected: FAIL — `logs` is not a verb.

- [ ] **Step 3: Implement `push_bundle` and `collect_bundle` in `hosts-pi.sh`**

`push_bundle host` reads stdin, and pipes it through `python3 - "$host"` which prints one JSON object per 400 lines, each `{"streams":[{"stream":{"job":"pi-diagnostics","host":"<host>"},"values":[["<now-ns>","<line>"],[...]]}]}` with `now-ns` per line, non-UTF-8 bytes replaced, and lines truncated at 262144 bytes. Each JSON object is sent with `"${PI_CURL:-curl}" -sS --fail --cacert "$CA" -H 'Content-Type: application/json' --data-binary @- "$LOKI_PUSH_URL"`; any non-zero exit makes `push_bundle` return 1.

`collect_bundle host` writes one `section: line` stream: the contents of `$ROOT/var/lib/hosts-pi/monitor.log` and `last-run.log` when present; and, only when `ROOT` is empty, `systemctl status --no-pager -n 0` for the four pi-backup units and `pi-backup-state`, `systemctl list-timers --all 'pi-backup*' --no-pager`, the last 400 journal lines for `pi-backup.service`, `pi-backup.timer`, `pi-backup-prune.service` and `pi-backup-prune.timer`, and `cmd_verify "$host"` with its exit status ignored. Everything a host would print under `systemctl` stays out of the `PI_ROOT` path, because the fixture has no systemd.

`cmd_logs "$host"` tees `collect_bundle` into a temp file, prints it, then pushes it; on push failure prints `export failed: …; the bundle above is the fallback` to stderr and exits 1. Under `PI_ROOT` it must not call `systemctl` or `journalctl` (the fixture has none), and when `$ROOT$INTERNAL_CA` is missing it prints `ca: missing …; nothing pushed` and exits 1.

- [ ] **Step 4: Implement `report` in the state script**

`cmd_report` returns 0 when `SERVICE_RESULT` is empty or `success`; otherwise it writes `journalctl -u pi-backup.service -n 200 --no-pager -o cat` to `$ROOT/var/lib/hosts-pi/last-run.log` (mode 0644), then, when `ROOT` is empty and the CA exists, pipes that file to the same curl call with `{"job":"pi-diagnostics","host":"$(hostname)"}`. Every failure prints one line and still returns 0, so the unit's result is never changed. `desired_backup_service` gains the second hook, `ExecStopPost=-/usr/local/lib/hosts-pi/pi-backup-state report`, after the `record` hook.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_pi_script.py -k "logs_ or report_does" -v`
Expected: 6 passed.

- [ ] **Step 6: Commit**

```bash
git add ansible/pi/hosts-pi.sh hack/tests/test_pi_script.py
git commit -m "🚀 feat(edge): export the backup journal to Loki, on demand and on failure"
```

---

### Task 4: The Loki push route, restricted to the two Pis

**Files:**
- Modify: `cluster/helm/monitoring/loki/values.yaml`, `cluster/helm/monitoring/loki/templates/ingressroute.yaml`

**Interfaces:**
- Consumes: nothing.
- Produces: `Middleware/monitoring/loki-push-allow` and `IngressRoute/monitoring/loki-push`, whose router matches `Host(loki.kub.internal) && PathPrefix(/loki/api/v1/push)`.

- [ ] **Step 1: Add the values**

Under `ingress:`, add:

```yaml
  push:
    enabled: true
    path: /loki/api/v1/push
    sourceRange:
      - 192.168.1.22/32
      - 192.168.1.38/32
```

with a comment: write-only endpoint for the edge Pis' diagnostics; no forward-auth because a host has no identity, and the allow-list is the gate; reads keep the gate.

- [ ] **Step 2: Render the two objects**

Append to `ingressroute.yaml`, guarded by `{{- if .Values.ingress.push.enabled }}`: a `Middleware` named `loki-push-allow` with `spec.ipAllowList.sourceRange` from the values; and an `IngressRoute` named `loki-push` on `websecure`, route match `Host(...) && PathPrefix(...)`, middlewares `kube-system-lan-only@kubernetescrd` then `loki-push-allow`, service and port from the existing values, `tls.options` `internal-tls` in `kube-system` — the same shape as the read router above it.

- [ ] **Step 3: Render the chart**

Run: `hack/check-charts.sh --only monitoring/loki` (or, when it has no `--only`, `helm dependency build cluster/helm/monitoring/loki && helm template test cluster/helm/monitoring/loki -f cluster/helm/monitoring/loki/values.yaml | grep -A12 'kind: IngressRoute'`)
Expected: two `IngressRoute` documents and one `Middleware`, the push router carrying both middlewares.

- [ ] **Step 4: Run the exposure check**

Run: `hack/check-exposure.sh --only monitoring/loki`
Expected: no violation for the push router (it carries `lan-only`).

- [ ] **Step 5: Commit**

```bash
git add cluster/helm/monitoring/loki/values.yaml cluster/helm/monitoring/loki/templates/ingressroute.yaml
git commit -m "🚀 feat(loki): a push route the edge Pis can reach, and nothing else can"
```

---

### Task 5: The Grafana rule

**Files:**
- None in the tree; Grafana's database is the store.
- Modify: `docs/reference/alerts.md` and `docs/reference/metrics.md` (the descriptions this task relies on)

**Interfaces:**
- Consumes: the series from Task 1, the route from Task 4.
- Produces: rule `EdgeBackupBroken` in folder `backup`, labelled `severity=warning`, `board=card`.

- [ ] **Step 1: Read the folder and datasource ids**

```bash
set -a; . ~/.config/secrets/homelab.env; set +a
G=https://grafana.kub.internal
curl -s "$G/api/folders" -H "Authorization: Bearer $GRAFANA_TOKEN" | head -c 400
curl -s "$G/api/datasources/name/Prometheus" -H "Authorization: Bearer $GRAFANA_TOKEN" | head -c 200
```

- [ ] **Step 2: Create the rule through the provisioning API**

`POST $G/api/v1/provisioning/alert-rules` with `folderUID` of `backup`, `ruleGroup: edge`, `interval: 300`, `for: 15m`, `noDataState: OK`, `execErrState: Error`, `labels: {severity: warning, board: card}`, annotations `summary: "edge backup on {{ $labels.job }} is failing or has not succeeded in 26 h"` and `description` naming `hosts-pi.sh logs <host>` and the runbook, and one query:

```
(time() - pi_backup_last_success_timestamp_seconds) > 93600
  or (pi_backup_last_exit_code != 0)
```

`datasourceUid` from step 1, `model.instant: true`, `refId: A`. Set `title: EdgeBackupBroken`.

- [ ] **Step 3: Prove the rule is wired**

```bash
curl -s "$G/api/v1/provisioning/alert-rules" -H "Authorization: Bearer $GRAFANA_TOKEN" \
  | python3 -c "import json,sys; [print(r['title'], r['labels']) for r in json.load(sys.stdin) if r['title']=='EdgeBackupBroken']"
```

Expected: one line, `{'severity': 'warning', 'board': 'card'}`. Then confirm the notification policy that routes `board=card` to `vikunja-alerts` still lists it (`GET /api/v1/provisioning/policies`).

- [ ] **Step 4: Commit the documentation change**

The alerts page gains the rule's row in the table and a paragraph saying it fires before `backup-verify`, names the host, and deliberately duplicates the verifier's card once per incident; the metrics page gains the new family beside the wg-vpn one, with the "a failing run leaves the success timestamp where it was" sentence.

```bash
git add docs/reference/alerts.md docs/reference/metrics.md
git commit -m "📝 docs(alerts): the edge backup rule and the series behind it"
```

---

### Task 6: The runbook and the remaining pages

**Files:**
- Create: `docs/runbooks/pi-backup.md`
- Modify: `docs/how-it-works/backups.md`, `docs/runbooks/pi-reflash.md`, `mkdocs.yml` (nav)

**Interfaces:**
- Consumes: the verbs and paths from Tasks 1–3.

- [ ] **Step 1: Write `docs/runbooks/pi-backup.md`**

Sections: what the two units do; the six series and what each answers; the install (`scp` the script and the root, `monitor`, `logs`, twice); the incident ladder (`EdgeBackupBroken` or `JobFailed` → `logs <host>` → the Loki query → the fix); why `setup` is not the installer (the wg-sync gate, card 888); and the note that a manual `stream` plus the timer is two snapshots in a day and costs nothing. Banner and `**Kind:**` line in the style of the other runbooks; blockquotes, no admonitions.

- [ ] **Step 2: Point the other pages at it**

`docs/how-it-works/backups.md`: one paragraph under the edge stream saying where its state and logs are now. `docs/runbooks/pi-reflash.md`: the CA copy as a numbered step, with the `--ca` flag. `mkdocs.yml`: add `runbooks/pi-backup.md` in the Runbooks section, next to the other Pi pages.

- [ ] **Step 3: Run the documentation checks**

Run: `hack/check-docs.sh --base origin/develop`
Expected: no broken links, every cited path exists, the new page is in the nav, no secret-shaped value.

- [ ] **Step 4: Commit**

```bash
git add docs/runbooks/pi-backup.md docs/how-it-works/backups.md docs/runbooks/pi-reflash.md mkdocs.yml
git commit -m "📝 docs(runbooks): how to install and read the edge backup's export"
```

---

### Task 7: Whole-branch verification and handover

**Files:** none.

- [ ] **Step 1: Run the full test suite**

Run: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests`
Expected: zero failures except `test_pi_script.py::test_setup_hands_the_pihole_leaf_to_the_panel_account`, which already fails on `develop`; name it in the handover rather than fixing it here.

- [ ] **Step 2: Run the chart and exposure checks**

Run: `hack/check-charts.sh` then `hack/check-exposure.sh`
Expected: both exit 0.

- [ ] **Step 2b: Prove the push route's gate, after the merge and sync**

```bash
set -a; . ~/.config/secrets/homelab.env; set +a
curl -s -o /dev/null -w '%{http_code}\n' -X POST \
  -H 'Content-Type: application/json' --data '{"streams":[]}' \
  https://loki.kub.internal/loki/api/v1/push
```

Expected: `403` — the router resolved and `loki-push-allow` refused a client that is not one of the two Pis. A `404`, a redirect or a login page means the route or the middleware is wrong.

- [ ] **Step 3: Rebase and push**

```bash
git fetch origin && git rebase origin/develop
git push origin HEAD
```

- [ ] **Step 4: Open the pull request**

Base `develop`; the body carries the cause, the design link, the operator's three commands and the duplicate-card note.

- [ ] **Step 5: Hand over the first run**

After the merge and the sync, the operator runs, per host:

```bash
scp ansible/pi/hosts-pi.sh ~/.config/secrets/kub-local/local-ca.pem vronteix@rbp0:/tmp/
ssh vronteix@rbp0 'sudo /tmp/hosts-pi.sh monitor rbp0 --ca /tmp/local-ca.pem'
ssh vronteix@rbp0 'sudo /tmp/hosts-pi.sh logs rbp0'
```

Then the same on `rbp1`. The session reads `pi_backup_*` from Prometheus and the bundle from Loki, finishes the diagnosis of the 27 November stop, and writes the cause on cards 939, 941 and 944.
