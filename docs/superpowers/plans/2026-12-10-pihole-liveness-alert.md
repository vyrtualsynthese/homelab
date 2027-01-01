# Pi-hole liveness alert — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Alarm when either edge Pi-hole stops answering DNS, or when the exporter can no longer read it, naming the Pi.

**Architecture:** A new `blackbox-pihole` static Prometheus job probes each Pi's resolver on `:53` every minute, so "stops answering" is measured on the path clients use rather than through the exporter. One Loki rule counts the exporter's own warnings per host, so a failed authentication or refused connection after a good period still pages — the exporter freezes its last values on a failed fetch, so absence alone cannot see it. Two rules in `homelab-core-fast`, recorded in the reference page.

**Tech Stack:** Prometheus (wrapper chart values), blackbox_exporter v0.30.0, Grafana unified alerting, Loki, Python `unittest` chart tests.

**Spec:** the card and the approved design in the session; facts re-verified 2026-12-10 against the live stack.

## Global Constraints

- Rule group `homelab-core-fast` (a `for` of 5 minutes or less), `noDataState: OK`, `execErrState: OK`.
- Prometheus datasource uid `PBFA97CFB590B2093`; Loki uid `P8E80F9AEF21F6940`.
- Addresses: `rbp0` 192.168.1.22, `rbp1` 192.168.1.38 (from `ansible/inventory/hosts.yml`).
- Prometheus basic auth `ops:$PROMETHEUS_AUTH_PASSWORD`; Grafana `$GRAFANA_TOKEN` with
  `--cacert ~/.config/secrets/kub-local/local-ca.pem`.
- Commit emoji prefix: `🚀` feature, `🐛` fix, `📝` docs.
- Rules live in Grafana's database; only the probe job, the module and the pages are committed.

## Review Focus

- A Pi that is up but whose resolver is down must fire `PiholeDnsDown`, not the exporter rule.
- A blip (one failed collection, as on 2026-12-10 16:23Z) must not page: the log rule needs recurrence.
- A rule that returns an empty vector while healthy must not carry `noDataState: Alerting`.
- The probe must not depend on cluster DNS: it dials the address it is given.
- Both targets carry distinct `host` labels, or one alert cannot name the Pi.

---

### Task 1: The probe module and the job

**Files:**
- Modify: `cluster/helm/monitoring/blackbox-exporter/values.yaml` (a module after `dns_ns_ashuvidz`)
- Modify: `cluster/helm/monitoring/prometheus/values.yaml` (a job after `blackbox-dns`)
- Test: `hack/tests/test_pihole_probe.py`

**Interfaces:**
- Produces: module `dns_a_pihole`; job `blackbox-pihole` with `host` ∈ {`rbp0`, `rbp1`}, `check: dns`, `module: dns_a_pihole`, 1 m interval.
- Consumes: `blackbox-exporter.monitoring.svc:9115`, the two inventory addresses.

- [ ] **Step 1: Write the failing test** — parse both values files; assert the module is `prober: dns`, `query_name: example.com`, `query_type: A`, carries no `validate_answer_rrs`, and the job is enabled at `1m` with the two `host` labels and the three relabels (`__address__`→`__param_target`, `__param_target`→`instance`, `module`→`__param_module`, `__address__`→ the Service).
- [ ] **Step 2: Run it; expect FAIL** (`pytest hack/tests/test_pihole_probe.py -q`).
- [ ] **Step 3: Add the module and the job**, with a comment stating why the probe reads the resolver and not the exporter.
- [ ] **Step 4: Run it; expect PASS**, then `hack/check-charts.sh` (or `helm template`/`helm lint` on the two wrappers).
- [ ] **Step 5: Commit.**

### Task 2: The two Grafana rules

**Files:**
- Live: two rules in `homelab-core-fast` through `POST /api/v1/provisioning/alert-rules`
- No repo file change in this task.

**Interfaces:**
- Consumes: `probe_success{job="blackbox-pihole", host=...}`; `{job="fluent-bit", service_name="pihole-exporter"}` log lines.
- Produces: `PiholeDnsDown` (critical), `PiholeExporterFailing` (warning).

- [ ] **Step 1: Validate both expressions** through the datasource proxy (Prometheus instant query, Loki query over 1 h); expect a `success` status and the shapes the design states (the probe returns 1 per host today; the log expression returns nothing on a quiet exporter).
- [ ] **Step 2: Create `PiholeDnsDown`**: `probe_success{job="blackbox-pihole"} == 0`, `for: 5m`, critical, summary naming `{{ $labels.host }}`.
- [ ] **Step 3: Create `PiholeExporterFailing`**: `sum by (host) (count_over_time({job="fluent-bit", service_name="pihole-exporter"} | regexp "contacting pihole-(?P<host>rbp[01])\\.kub\\.local" [10m])) > 5`, `for: 5m`, warning.
- [ ] **Step 4: Read both back** and confirm expression, `for`, severity and group.
- [ ] **Step 5: No commit** — nothing in the repo changed; the handover names the rule uids.

### Task 3: The pages

**Files:**
- Modify: `docs/reference/alerts.md` (two table rows; a paragraph on the pair and the frozen-value trap; correct the known-gap line)
- Modify: `docs/observability-conventions.md` (the new static job, beside the cloud probes)

- [ ] **Step 1: Write both rows and the paragraph**, naming what each rule catches and why `absent()` is not enough.
- [ ] **Step 2: Update the "no metrics for the Pi-hole resolver" gap** to the probe that now exists.
- [ ] **Step 3: Run `hack/check-docs.sh --base origin/develop` and the pytest suite; expect exit 0.**
- [ ] **Step 4: Commit.**

### Task 4: Handover

- [ ] **Step 1:** Correct the card body's two stale facts with a `PATCH … X-Vikunja-Format: markdown`.
- [ ] **Step 2:** Push the branch, open the PR against `develop`.
- [ ] **Step 3:** Hand the card to Validation with `PR:`, `Cards:`, `Memory:`, `Verification`, `Security:`, `Observability:`; run `audit.py --project 2 --task 867`.
