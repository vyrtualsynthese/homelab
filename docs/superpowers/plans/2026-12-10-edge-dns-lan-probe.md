# Edge DNS LAN probe — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Pi-hole that stops answering LAN names, or whose Unbound recursor stops
resolving public names, alerts for that Pi and for no other.

**Architecture:** The `blackbox-pihole` job already asks each Pi a public name
(`example.com`) every minute, and `PiholeDnsDown` fires on `probe_success == 0`
(card #867, live). This change adds a second question per Pi — a name Pi-hole answers
from its own local overrides, `grafana.kub.internal` — so the two halves of the path
are measured apart: a public-name failure is the recursor, a LAN-name failure is
dnsmasq's local answers (`02-my-wildcard-dns.conf`), and both failing is the Pi
itself. No rule is created: the existing one covers both series. The recursor gets no
scrape target of its own, and the reason is written down.

**Tech Stack:** Prometheus wrapper chart (static scrape config), blackbox_exporter
v0.30.0 DNS module, Grafana unified alerting (annotation edit only), Python
`unittest` chart tests.

**Spec:** the card [/tasks/1507](/tasks/1507) and the pattern card #867 shipped.

## Global Constraints

- Addresses from `ansible/inventory/hosts.yml`: `rbp0` 192.168.1.22, `rbp1` 192.168.1.38.
- The LAN name is answered from `02-my-wildcard-dns.conf`: `address=/kub.internal/192.168.1.46`.
- The probe dials the Pi by address; it must never depend on cluster DNS.
- The rule stays `probe_success{job="blackbox-pihole"} == 0`, `for: 5m`, critical,
  `noDataState: OK`, `execErrState: OK` in `homelab-core-fast`.
- Rules live in Grafana's database; only the module, the job and the pages are committed.
- Commit emoji prefix: `🚀` feature, `📝` docs.

## Review Focus

- A LAN-only failure must name the LAN check, not claim `example.com` failed.
- The `instance` label must stay the dialled address so the group_by still collapses
  two failing checks on one Pi into one message.
- The job must keep asking the public name: removing it would lose the recursor signal.
- A LAN name that Pi-hole rewrites must not be validated against a public address.

---

### Task 1: The module and the second target per Pi

**Files:**
- Modify: `cluster/helm/monitoring/blackbox-exporter/values.yaml` (after `dns_a_pihole`)
- Modify: `cluster/helm/monitoring/prometheus/values.yaml` (`blackbox-pihole`)
- Test: `hack/tests/test_pihole_probe.py`

**Interfaces:**
- Produces: module `dns_a_lan_kub_internal`; `blackbox-pihole` targets with
  `check: public` (module `dns_a_pihole`) and `check: lan` (module
  `dns_a_lan_kub_internal`), both `host: rbp0|rbp1`.
- Consumes: `blackbox-exporter.monitoring.svc:9115`; the two inventory addresses.

- [ ] **Step 1: Extend the failing test** — assert the LAN module asks
  `grafana.kub.internal` A with `fail_if_none_matches_regexp` naming `192.168.1.46`,
  and that the job carries four targets: one per host per check.
- [ ] **Step 2: Run it; expect FAIL.**
- [ ] **Step 3: Add the module and the two targets**, renaming the existing
  `check: dns` to `check: public`.
- [ ] **Step 4: Run the test; expect PASS**, then `helm template` on both wrappers.
- [ ] **Step 5: Commit.**

### Task 2: The rule's words, and the recursor decision

**Files:**
- Live: `PiholeDnsDown` (`ag6veij9lbmkge`) annotations through
  `PUT /api/v1/provisioning/alert-rules/ag6veij9lbmkge`
- Modify: `docs/reference/alerts.md` (row, the two-rule paragraph, known-gaps line)
- Modify: `docs/observability-conventions.md` (the edge-resolvers bullet)

**Interfaces:**
- Consumes: `probe_success{job="blackbox-pihole", check="public"|"lan", host=...}`.
- Produces: a description and summary that name `{{ $labels.check }}`, and the
  recorded decision "the probe is enough; Unbound gets no scrape target".

- [ ] **Step 1: Validate both series** through Prometheus (`probe_success`, expect 1).
- [ ] **Step 2: Update the rule's annotations** and read them back.
- [ ] **Step 3: Update both pages**, including why no Unbound exporter.
- [ ] **Step 4: `./hack/check-docs.sh --base origin/develop`; expect 0 problems.**
- [ ] **Step 5: Commit.**

### Task 3: Verification

- [ ] **Step 1:** Run the two modules in a local blackbox container against both
  Pis: four `probe_success` values of 1.
- [ ] **Step 2:** With rbp1's `unbound` stopped, the public check is 0 for rbp1 and
  the LAN check stays 1; rbp0 stays 1 on both. Restart it and read 1 again.
- [ ] **Step 3:** Point the LAN module at a port with nothing on it: expect 0, so the
  probe proves absence rather than always answering.
- [ ] **Step 4:** Full suite: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests`.

### Task 4: Handover

- [ ] **Step 1:** Correct the card body's stale fact — the public probe and
  `PiholeDnsDown` already exist (card #867); this card adds the LAN check and the
  recursor decision.
- [ ] **Step 2:** Push the branch, open the PR against `develop`, write the handover.
