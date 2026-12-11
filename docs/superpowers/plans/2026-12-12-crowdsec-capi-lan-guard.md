# CrowdSec CAPI LAN guard: gauge and alert

Card: [/tasks/1558](/tasks/1558). Blocker #933 is done: `homelab-lan` holds 8 values in the LAPI
database, and its git record is `docs/runbooks/crowdsec.md` proof 5.

## What and why

The allowlist that filters the CAPI blocklist is database state. A rebuild from an empty
`crowdsec-db-pvc`, or a dropped allowlist name, leaves the next CAPI pull inserting guarded addresses
with nothing in git or in a test able to see it. `cs_active_decisions` counts decisions but carries no
value, so no existing Prometheus family can answer "did CAPI ban my LAN".

The change adds two gauges to the existing `security-exporter` and one Grafana rule that reads them:
`homelab_crowdsec_capi_guarded_decisions` (active CAPI decisions that overlap an allowlist entry) and
`homelab_crowdsec_allowlist_items{allowlist="homelab-lan"}` (the allowlist's size). The rule fires when
the count is not 0 or the size is not 8.

## Reuse before build

- **`prometheus-crowdsec-exporter`** (GitLab, Tim Trense, active 2026-12-09) already exports decisions,
  alerts and allowlists. Rejected: its `decisions` family carries every decision's `value` — the
  offending address — as a label, and this cluster's Prometheus answers unauthenticated on the LAN.
  The existing exporter's first design rule is that no visitor address becomes a label. It would also
  add a second exporter whose freshness no rule reads.
- **A new exporter of our own** would duplicate the poll loop, the optional-credential pattern and the
  timestamp `SecurityStackBlind` reads. Extending `security-exporter` is one source in a process that
  already owns "a failed read keeps the last snapshot".
- The gauges are two numbers and two calls: no library or upstream collector is needed beyond Python's
  `urllib` and `ipaddress`.

## Decisions

- **One credential: a machine (watcher).** `POST /v1/watchers/login` issues a JWT that reads both
  `GET /v1/alerts` (the call `cscli decisions list` makes) and `GET /v1/allowlists`. A bouncer key
  would read `/v1/decisions` but not the allowlist, so it would need a second credential. The exporter
  logs in once per poll; the token's hour-long life is longer than the 60 s interval.
- **The guarded ranges are the allowlist's own entries**, not a copy in the exporter. The four CIDRs
  and four node addresses live in `docs/runbooks/crowdsec.md` and are pinned to the chart's
  postoverflow by a test; a second copy in the exporter would be the place a policy drifts. A decision
  is guarded when its value **overlaps** any entry, so a wider CAPI range covering the LAN counts too.
- **A missing allowlist publishes 0**, a measurement, so the rule fires. It is not "no data".
- **A failed LAPI read raises**, so `measure()` keeps the previous snapshot and
  `homelab_security_exporter_last_success_timestamp_seconds` freezes — the timestamp
  `SecurityStackBlind` reads.
- **No credential means no CAPI family**, mirroring the authentik-token pattern: the pod starts
  posture-only rather than in `CreateContainerConfigError`. The switch is the Secret, and the manual
  step is named in the runbook and `docs/secrets.md`.
- **Rule** `SecurityCapiLanBan`, `homelab-core-fast`, `for: 5m`, critical, `noDataState: OK` (the
  exporter's timestamp covers a failed read, and `SecurityStackBlind` names the guard family's
  absence, so an unarmed guard is loud). Expression:
  `((sum(homelab_crowdsec_capi_guarded_decisions) > bool 0) + (sum(homelab_crowdsec_allowlist_items) != bool 8)) > bool 0`.
  The halves are added, not `or`-ed: two `sum()`s share an empty label set and `or` would suppress the
  second. `bool` keeps each term a clean 1, so a size of 0 fires instead of returning 0.

## Tasks

1. **Exporter, pure helpers** (`files/exporter.py`): `allowlist_entries()` and
   `guarded_decisions()`; overlap with `ipaddress`. Tests first in `hack/tests/test_security_exporter.py`.
2. **Exporter, transport and state**: `crowdsec_login()`, `crowdsec_get()`, a `Crowdsec` field on
   `Snapshot`, `measure()` and `render()`. Transport tests use the injected opener, no network.
3. **Chart**: `values.yaml` gains `crowdsec.url`, `.allowlist`, `.machineId`, `.secretName`,
   `.secretKey`; `templates/deployment.yaml` exports them, the password optional.
4. **Network policy**: `values/security.yaml` opens the LAPI's 8080 to the exporter pod; the test in
   `hack/tests/test_network_policy_chart.py` holds it.
5. **Grafana exports**: the new rule in `rules.json`; two danger terms and a *CAPI guard* stat panel in
   `dashboard.json`; tests in `test_security_alert_export.py` and `test_security_dashboard_export.py`.
6. **Docs**: `docs/reference/alerts.md` (row, prose, count to nine, what-it-reads row);
   `docs/reference/dashboards.md` (expression, level text, the new panel);
   `docs/secrets.md` (the machine Secret); `docs/runbooks/crowdsec.md` (credential creation and proof).
7. **Verify**: `pytest hack/tests`, `check-charts`, `check-app-version`, `check-docs`,
   `check-exposure`, on the rebased tree.
