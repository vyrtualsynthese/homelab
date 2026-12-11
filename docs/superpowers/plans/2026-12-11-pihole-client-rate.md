# Per-client query rate from the edge Pi-holes — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Publish `pihole_client_queries_per_minute` per client from both edge Pis through the node-exporter textfile collector, show it on a panel and warn on a sustained rate near the limit.

**Architecture:** A new `hosts-pi.sh rate` oneshot, run every minute by a systemd timer, opens `/home/<user>/dockers/etc-pihole/pihole-FTL.db` read-only, counts each client's queries in the fully-flushed minute ending 60 s ago, and rewrites `pihole_client_rate.prom` atomically. Prometheus already scrapes the Pis' node-exporter on `:9100`.

**Tech Stack:** bash (`ansible/pi/hosts-pi.sh`), Python 3 stdlib `sqlite3`, systemd timer, node-exporter textfile, Grafana unified alerting.

**Spec:** `docs/superpowers/specs/2026-12-11-pihole-client-rate-design.md`

## Global Constraints

- Verify the Pis' own files are rendered once and compared byte-for-byte; `setup` writes, `verify` compares, `render` prints.
- The metric label is `client`, the address exactly as FTL stores it; the Pi is already named by the scrape job's `job` label.
- Window `[now-120, now-60)`, exactly one minute, divided by nothing.
- Write the file `0644` in `/var/lib/node-exporter/textfile`, atomically, and leave no `*.tmp`.
- No secret, no new network listener, no image, no Prometheus job change.
- Commit emoji prefix: `🚀` feature, `🐛` fix, `📝` docs.

## Review Focus

- A missing or empty database must not write a half-file, and `verify` must name it.
- A client seen in the window must appear; one that stops must disappear on the next run.
- The timer must run the **installed** `/usr/local/sbin/hosts-pi.sh`, because systemd starts from `/`.
- The panel must not expose per-client names publicly.

---

### Task 1: The producer and its timer

**Files:**
- Modify: `ansible/pi/hosts-pi.sh` (constants, `cmd_rate`, `desired_rate_*`, `setup`, `verify`, `render`, dispatch)
- Create: `ansible/playbooks/templates/runners/systemd/pihole-client-rate.service`
- Create: `ansible/playbooks/templates/runners/systemd/pihole-client-rate.timer`
- Test: `hack/tests/test_pi_script.py`

**Interfaces:**
- Produces: `hosts-pi.sh rate` writes `/var/lib/node-exporter/textfile/pihole_client_rate.prom`.
- Consumes: `STACK_DIR/etc-pihole/pihole-FTL.db`, `TEXTFILE_DIR`.
- Unit: `ExecStart=/usr/local/sbin/hosts-pi.sh rate`, `OnCalendar=*:0/1`.

- [ ] **Step 1: Write the failing tests** in `hack/tests/test_pi_script.py`:
  - `test_rate_counts_each_client_over_one_full_minute`: build a fixture root, create a SQLite database at `dockers/etc-pihole/pihole-FTL.db` with `CREATE TABLE queries(timestamp INTEGER, client TEXT)`, insert two clients in the counted window and one query in each excluded minute; run `rate`; assert the two counts and the excluded rows absent.
  - `test_rate_writes_a_readable_file_and_leaves_no_temp`: assert the file is `0644`, the directory `0755`, and no `*.tmp` remains.
  - `test_rate_rewrites_the_whole_file_so_a_stopped_client_disappears`: run twice with different rows; assert the first client is gone.
  - `test_rate_names_a_missing_database_and_writes_nothing`: no database; assert a non-zero exit and a message naming the path.
  - `test_setup_places_the_rate_units_and_verify_names_a_different_one`: fixture, `setup`, assert both units and the timer `OnCalendar`; rewrite the timer, assert `verify` exits 1 naming it.
  - `test_render_prints_the_rate_units`: assert the service and timer blocks are in `render`.
- [ ] **Step 2: Run the tests; expect FAIL** (`uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_pi_script.py -k rate`).
- [ ] **Step 3: Implement** `cmd_rate` with a `python3 -` heredoc (`mode=ro`, `timeout=10`, `BEGIN` read, `os.replace` into place, `0o644`), the two unit templates, the `desired_*` renders, the `setup` write/enable, the `verify` compare, the `render` block and the dispatch case.
- [ ] **Step 4: Run the tests; expect PASS.**
- [ ] **Step 5: Run the whole checker suite and `hack/check-docs.sh --base origin/develop`.** Expect exit 0.
- [ ] **Step 6: Commit.**

### Task 2: The panel and the alert

**Files:**
- Live change only: `homelab-network` dashboard, one rule in `homelab-core-fast` via `POST /api/v1/provisioning/alert-rules`.

**Interfaces:**
- Consumes: `pihole_client_queries_per_minute{client,job}` after the operator deploys Task 1; validate the query with `POST /api/ds/query` before the series exist.

- [ ] **Step 1: Add a row and one timeseries panel** to `homelab-network` (`topk(10, pihole_client_queries_per_minute)` by `client` and `job`, legend `{{client}} · {{job}}`), kept out of any public board.
- [ ] **Step 2: Create `PiholeClientRateHigh`**: `avg_over_time(pihole_client_queries_per_minute[5m]) > 5000`, `for: 2m`, warning, annotation naming the client and Pi.
- [ ] **Step 3: Read both back** and confirm the query parses. A firing test waits for the operator's deploy and synthetic client.

### Task 3: Documentation

**Files:**
- Modify: `ansible/pi/README.md` (owned files and the timer)
- Modify: `docs/observability-conventions.md` (how the Pi metric gets in)
- Modify: `docs/reference/metrics.md` (the metric and its window)
- Modify: `docs/reference/alerts.md` (the rule and the known gap it closes)
- Modify: `docs/reference/dashboards.md` (the new panel)

- [ ] **Step 1: Update each page**, naming the producer, the metric, the window, the panel and the rule.
- [ ] **Step 2: Run `hack/check-docs.sh --base origin/develop`**; expect exit 0.
- [ ] **Step 3: Commit.**

### Task 4: Handover

- [ ] **Step 1:** Push the branch, open a PR against `develop`.
- [ ] **Step 2:** Hand the card to Validation with `PR:`, `Cards:`, `Memory:`, `Verification`, `Security:`, `Observability:` lines; run `audit.py --project 2 --task 1450`.
