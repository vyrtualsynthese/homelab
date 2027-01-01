# Pi-hole rate-limit alert — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship each edge Pi's FTL rate-limit lines to Loki and alert in Grafana when a client is rate-limited, naming the client and the Pi.

**Architecture:** A Fluent Bit service joins the edge compose, tails `/var/log/pihole/FTL.log`, filters to rate-limit lines, and pushes to the existing Loki push route. `hosts-pi.sh` renders its config per host. Two Grafana alert rules read the stream.

**Tech Stack:** Fluent Bit 5.2.1, Docker Compose on the edge Pis, bash (`hosts-pi.sh`), Grafana unified alerting + Loki.

**Spec:** `docs/superpowers/specs/2026-12-09-pihole-rate-limit-alert-design.md`

## Global Constraints

- Image tag `cr.fluentbit.io/fluent/fluent-bit:5.2.1` (same as `cluster/helm/monitoring/fluent-bit`).
- Stream labels `job="pihole-ftl"`, `host="rbp0"|"rbp1"`.
- Loki push URL `https://loki.kub.internal/loki/api/v1/push`; TLS verified against
  `/usr/local/share/ca-certificates/ashulab-internal-ca.crt`; never `insecure_skip_verify`.
- The compose file is byte-identical on both hosts; only the rendered `fluent-bit.conf` differs.
- The Pi-hole log directory is `/var/log/pihole` inside the container, exposed as `./logs/pihole`.
- No secrets in the templates.
- Commit emoji prefix: `🚀` feature, `🐛` fix.

## Review Focus

- A Pi that is reflashed and run through `setup` must end with the shipper up, the same way it gets
  Caddy and Pi-hole. A missing `./logs/pihole` directory must not silently swallow the stream.
- A log line that is not a rate-limit must not reach Loki and must not fire the rule.
- A rotated or truncated `FTL.log` must not stop the tail from following it.
- A client present in only one of the two alert rules must still fire the rule it matches.
- The alert must not fire on the existing historical rate-limit lines (they are not in Loki).

---

### Task 1: The edge shipper and its host wiring

**Files:**
- Create: `ansible/playbooks/templates/runners/fluent-bit.conf`
- Modify: `ansible/playbooks/templates/runners/docker-compose.yml`
- Modify: `ansible/pi/hosts-pi.sh` (`desired_fluent_bit`, `cmd_render`, `setup`, `cmd_verify`)
- Test: `hack/tests/test_pi_script.py`

**Interfaces:**
- Produces: `desired_fluent_bit <host>` prints the rendered config; `setup` writes it to
  `$STACK_DIR/fluent-bit.conf`; `verify` compares it; `render` prints it.
- Consumes: `$TEMPLATES/fluent-bit.conf`, the `@EDGE_HOST@` placeholder, `INTERNAL_CA`.

- [ ] **Step 1: Write the failing tests** in `hack/tests/test_pi_script.py`:
  - `test_the_edge_compose_runs_a_fluent_bit_shipper`: parses the compose and asserts a
    `fluent-bit` service exists with image ending `fluent-bit:5.2.1`, a read-only mount of
    `./logs/pihole`, the CA file mounted read-only, and that `pihole` mounts `./logs/pihole` at
    `/var/log/pihole`.
  - `test_the_shipper_config_keeps_only_rate_limit_lines_and_verifies_tls`: reads the rendered
    config for `rbp0`; asserts `Path /var/log/pihole/FTL.log`, `job=pihole-ftl`, `host=rbp0`,
    `tls.ca_file /etc/ssl/certs/ashulab-internal-ca.crt`, `tls.verify On`, no
    `insecure_skip_verify`, a `grep` filter matching `Rate-limiting|rate-limitation`, and no
    `@EDGE_HOST@` left.
  - `test_setup_places_the_shipper_config_and_verify_names_a_different_one`: fixture, `setup`, assert
    the placed file equals render, rewrite it, assert `verify` exits 1 naming the path.
- [ ] **Step 2: Run the tests; expect FAIL** (`pytest hack/tests/test_pi_script.py -k fluent -q`).
- [ ] **Step 3: Add `fluent-bit.conf`** with `[SERVICE]`, `[INPUT] tail`, `[FILTER] grep`,
  `[OUTPUT] loki` as the spec fixes; write `desired_fluent_bit` as a `sed` of `@EDGE_HOST@`; write,
  render and verify the file in `hosts-pi.sh`; add the service and the pihole log mount.
- [ ] **Step 4: Run the tests; expect PASS.**
- [ ] **Step 5: Validate the config with the real image:** `--dry-run -c` expecting exit 0, then a
  run against a sample FTL log with a `[OUTPUT] loki` pointed at a throwaway Loki container,
  confirming the stored line is the message alone (that is what proves `Drop_Single_Key raw`; a
  `stdout` output never exercises the Loki line packing). `Drop_Single_Key log` was measured on
  2026-12-09 to fail start-up with `invalid 'drop_single_key' value`.
- [ ] **Step 6: Commit.**

### Task 2: The Grafana alert rules

**Files:**
- No repo file changes except `docs/reference/alerts.md` (Task 3).
- Live change: two rules in `homelab-core-fast` via `POST /api/v1/provisioning/alert-rules`.

**Interfaces:**
- Consumes: Loki datasource uid `P8E80F9AEF21F6940`; stream `{job="pihole-ftl", host=~"rbp0|rbp1"}`.

- [ ] **Step 1: Query Loki** for the stream; before the shipper is deployed it returns nothing, so
  validate the LogQL syntax with `POST /api/ds/query` and expect no parse error.
- [ ] **Step 2: Create `PiholeRateLimitSustained`** in `homelab-core-fast`, condition
  `sum by (client, host) (count_over_time({job="pihole-ftl"} |= "Rate-limiting" | regexp "Rate-limiting (?P<client>[0-9a-fA-F:.]+) for at least (?P<secs>[0-9]+) seconds" | secs >= 10 [5m])) > 0`,
  `for: 1m`, warning. The `sum by` drops the captured `secs` from the series identity, and the
  address capture accepts IPv6.
- [ ] **Step 3: Create `PiholeRateLimitRepeated`** with
  `sum by (client, host) (count_over_time({job="pihole-ftl"} |= "Rate-limiting" | regexp "Rate-limiting (?P<client>[0-9a-fA-F:.]+) for at least (?P<secs>[0-9]+) seconds" [5m])) > 2`,
  `for: 1m`, warning. Without the `sum by`, three episodes of different durations are three series
  of one and never cross the threshold.
- [ ] **Step 4: Read both back** and confirm the queries parse and the labels are as set. A live
  firing test waits for the operator's `setup` run, because the session has no root shell on a Pi.

### Task 3: Documentation

**Files:**
- Modify: `docs/reference/alerts.md` (the rule table and a paragraph)
- Modify: `docs/observability-conventions.md` (how the edge FTL stream gets in)
- Modify: `docs/reference/log-budget.md` (the new low-volume stream)
- Modify: `ansible/pi/README.md` (the owned-files table and the shipper)
- Modify: `docs/secrets.md` only if a new secret is introduced (none expected)

- [ ] **Step 1: Update each page**, naming the shipper, the stream labels, the two rules, and the
  operator's deploy step.
- [ ] **Step 2: Run `hack/check-docs.sh --base origin/develop`** and the full pytest suite; expect
  exit 0.
- [ ] **Step 3: Commit.**

### Task 4: Handover

- [ ] **Step 1:** Push the branch, open a PR against `develop`.
- [ ] **Step 2:** Hand the card to Validation with `PR:`, `Cards:`, `Memory:`, `Verification`,
  `Security:`, `Observability:` lines; run `audit.py --project 2 --task 1320`.
