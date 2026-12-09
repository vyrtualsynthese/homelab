# Pi-hole per-client rate limit — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Raise the edge Pi-holes' per-client query limit from the 1000/60 s default to 10000/60 s, so a
client's burst is delayed rather than deadlocked, and apply it to both Pis.

**Decision:** raise, not disable. A client that keeps sending while blocked is carried into the next
fixed window, so the default does not throttle a burst, it refuses it for as long as the burst lasts
(the 2026-12-03 incident: 35 minutes of REFUSED). 10000/min is 167/s, ten times the demand the one
affected client was measured at (1009/min) and far above the next-busiest client (176/min in 24 h). It
keeps the per-client backstop against a runaway or compromised host, which disabling would remove on a
LAN where Pi-hole is the only resolver. rbp0 carried 10000 before the two hosts were given one file.

**Tech Stack:** `ansible/pi/hosts-pi.sh`, the rendered `pihole.settings` template, `pytest` for
`hack/tests/test_pi_script.py`, SSH + `docker exec` for the live check.

**Card:** [/tasks/1322](/tasks/1322)

### Task 1: The value and its record

**Files:**
- Modify: `ansible/playbooks/templates/runners/pihole.settings`
- Modify: `hack/tests/test_pi_script.py` (the expected-settings line)

- [ ] Step 1: change `FTLCONF_dns_rateLimit_count` to `10000` and replace the comment with the
  measured reasoning (fixed window, carry-over, the two peaks).
- [ ] Step 2: update the test's expected line; run
  `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_pi_script.py -k settings`, expect PASS.

### Task 2: The pages that name the old number

**Files:**
- Modify: `ansible/pi/README.md` (the shipper paragraph)
- Modify: `docs/reference/alerts.md` (the 10-second-floor sentence)

- [ ] Step 1: name the configured limit rather than the old default on both pages.
- [ ] Step 2: `hack/check-docs.sh --base origin/develop`, expect exit 0.

### Task 3: Apply to both Pis

- [ ] Step 1: copy the ansible tree to each Pi's `/tmp` and run `sudo hosts-pi.sh setup <host>`; it
  recreates the pihole container only when `pihole.settings` changed.
- [ ] Step 2: `hosts-pi.sh verify <host>` prints one line and exits 0.

### Task 4: Verification

- [ ] Step 1: `docker exec pihole pihole-FTL --config dns.rateLimit.count` answers 10000 on both.
- [ ] Step 2: a synthetic ~30/s burst (1800 queries over 60 s, local wildcard names so nothing reaches
  the upstream) locks nothing: after it, a lookup still answers, and FTL.log holds no new
  `Rate-limiting` line for the test client.
- [ ] Step 3: ordinary lookups on both Pis answer.
