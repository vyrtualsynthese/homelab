# Security dashboard: an export, not a source

Grafana's database is the authority for `Homelab · Security`. This file is a **snapshot taken on
2026-11-25, corrected on 2026-11-27, 2026-12-04, twice on 2026-12-10, extended on 2026-12-11,
applied with the CAPI guard on 2026-12-12, extended with the CrowdSec detail row on 2026-12-15,
corrected when the CrowdSec web UI was retired on 2026-12-15, corrected for the exporter
container label later that day, and refreshed on 2026-12-16 with the world map and readability
pass**,
committed so the panels and their
expressions can be read in a pull request and restored
by hand if the database is lost. Nothing in this repository applies it: there is no configmap, no
sidecar and no provisioning entry, and Grafana never reads this directory — the same rule the Traefik
export beside it states, for the same reason (two sources of truth in one folder).

| File | What it holds |
|---|---|
| `dashboard.json` | A direct `POST /api/dashboards/db` body: `{dashboard, folderUid: "homelab", overwrite: true}`. Twenty-one panels in seven rows, uid `homelab-security`, version 31. |
| `rules.json` | The ten security rules, as `GET /api/v1/provisioning/alert-rules` returns them, in creation order. Nine are in `homelab-core-fast`, `SecurityExposureDrift` in `homelab-core`. `SecurityAttackSustained` was deleted from the database on 2026-11-26 and is no longer in this copy; `AuthentikSignInSuccessAfterBurst` was added the same day, `SecurityHeartbeatStalled` on 2026-12-11, and `SecurityCapiLanBan` on 2026-12-12. |

The 2026-12-04 correction removed one defect and one blind spot. `Bans active` now carries *local
bans* (`cs_active_decisions{origin="crowdsec"}`) and *blocklist* (`fw_bouncer_banned_ips`) as two
named values, because the second is about fifteen thousand CAPI entries whenever it exists and was
being read as an incident count. The danger state dropped `sum(fw_bouncer_banned_ips) > 0`, which
pinned the tile at 1 forever, and gained the `crowdsec-agent` DaemonSet's ready count, because the
AppSec pod kept `cs_parser_hits_ok_total` alive through a forty-hour agent outage on 2026-12-03.

The 2026-12-10 correction is the rule and tile side of the same install: `SecurityStackBlind` gained
`absent(cs_features{feature="waf",type="appsec"})` and its message now names a missing AppSec pod
(card #1239), and the danger state gained the same term. The WAF is fail-open, so its death leaves
the sign-in page answering and blocks nothing: no refused request, no rule hit, nothing that would
alert by itself — only the scrape that stopped.

Re-exported again on 2026-12-10, version 19, after the layout and render passes: the nine panels keep their
expressions and gain four named rows, *Posture* states the exporter age's unit in seconds, and the
firewall panel formats the journal line into node and message.

Re-exported once more on 2026-12-11, version 23, with the CrowdSec row: six panels and their header
between the *Now* row and *Traffic*, and the rule `SecurityHeartbeatStalled` in `rules.json`. After
the first render the decisions table lost its scenario and origin columns to a `format: table`
omission, the per-pod hits legend was clipped, and the two hit rates shared an axis across a 12× range;
the three passes fixed exactly those.

**2026-12-12, version 24, the CAPI guard (card #1558).** The rule `SecurityCapiLanBan` and the
`CAPI guard` shape under the CrowdSec row were created through the API after the code merged, and the
live `SecurityStackBlind` gained `absent(homelab_crowdsec_allowlist_items)` and the sentence naming
it. This copy is the re-export taken after both were applied, so it matches the database: ten rules,
`SecurityCapiLanBan` at id 107, and the guard reading 0 guarded and 8 allowlisted on the day.

**2026-12-12, `SecurityHeartbeatStalled` and a restarted LAPI.** The CAPI half of the rule fired at
21:42, six minutes after the LAPI pod restarted at 21:36, because the fresh process reports `0` for
`cs_capi_last_pull_timestamp` while its own database knew the last pull was 20:38 and had scheduled
the next for 23:33. The expression now reads a zero sample only once the pod is 2.5 h old, so a
restart is not a missed pull; `rules.json` is the re-export taken after the fix, and the alert
returned to Normal when the 23:33 pull landed.

**2026-12-15, version 25, the CrowdSec detail row (card #1675).** Four panels and their header
between the *CrowdSec* row and *Traffic*: *Which scenarios and countries are banned now?* (Prometheus,
`homelab_crowdsec_local_decisions_active`), *Which countries sent alerts in the last 24 h?*
(Prometheus, `homelab_crowdsec_local_alerts_24h`), *Which cities sent alerts in the last 24 h?* and
*What did local alerts and decisions do recently?* (Loki, the exporter's JSON lines, the recent table
extracts the JSON fields). The exporter half ships in
`cluster/helm/security/security-exporter/`: it reads the local alerts and active decisions from the
LAPI with the machine credential it already holds and publishes only bounded labels (scenario, origin,
ISO country) to Prometheus, keeping the address and the city in the gated Loki store. The city name
comes from the official `GeoLite2-City.mmdb` copied out of the pinned CrowdSec image by the
`geoip-data` init container; the reader is the vendored pure-Python `maxminddb` package. Until that
chart syncs the two new Prometheus families are absent and the Loki stage is empty; no rule was added.

**2026-12-15, version 26, the web UI retired (card #1676).** The heartbeat panel's query and
description and the `SecurityHeartbeatStalled` rule's description no longer name `crowdsec-web-ui`;
the dashboard description now calls the detail row a triage view. The live Grafana database and this
snapshot were updated together, and the stale `CrowdsecWebUiRefreshStalled` rule was deleted.

**2026-12-15, version 27, the exporter container label.** The two Loki panels queried
`container="security-exporter"`, but the pod's container is named `exporter`, so both read empty
while the JSON lines were in Loki under `{namespace="security", container="exporter"}`. Both
queries now use the real label and return data; the live database and this snapshot match.

**2026-12-16, versions 28–31, the world map and readability pass.** The *Which countries sent alerts*
table became a Geomap, *Where did local alerts come from in the last 24 h?*: one marker per country,
placed by Grafana's countries gazetteer from the ISO two-letter code already in the Prometheus label,
sized and coloured by alert count, with `topk` dropped so no country is silently omitted. The row
beside the CAPI guard gained a text panel stating the two expected values (0 guarded, 8 allowlisted)
and the runbook path; the guard tiles themselves now colour by those expectations — 0 guarded is the
healthy reading, and a red guarded tile means `SecurityCapiLanBan` has something to act on. Readability
changes: *Bans active* shows the *local bans* and *blocklist* labels again (the blocklist stays
neutral grey), the heartbeat panel is a current-value table that hides the restarted-LAPI zero and
dedupes machines instead of a nine-line graph squashed by the 7200 s CAPI sawtooth, the scenarios
table dropped its constant `origin` column, raw headers got plain names (`scenario`, `host`,
`status`, `address`, `alerts`), and the recent table reordered and sized its columns.

## What the twenty-one panels read

| Panel | Datasource | Reads |
|---|---|---|
| Danger state | Prometheus | the three `homelab_security_*` posture gauges, `homelab_security_exporter_last_success_timestamp_seconds`, `cs_active_decisions`, `cs_parser_hits_ok_total`, the `crowdsec-agent` DaemonSet's ready count, `traefik_router_requests_total`, `homelab_authentik_signins_15m`, and the CAPI guard's two gauges |
| Bans active | Prometheus | `cs_active_decisions{origin="crowdsec"}` (*local bans*) and `fw_bouncer_banned_ips` (*blocklist*), the latter scraped from the host bouncer on `streaming:60601` |
| Posture | Prometheus | `homelab_security_{ingress_routes,ungated_routes,public_hosts,privileged_workloads}`, `homelab_security_exporter_last_success_timestamp_seconds` |
| Active decisions, by scenario and origin | Prometheus | `sum by (reason, origin) (cs_active_decisions)`, with the `crowdsecurity/` prefix stripped from the scenario — `CAPI` is the blocklist, `crowdsec` this installation's own bans |
| Alerts and bucket overflows, per hour | Prometheus | `sum(increase(cs_alerts[1h]))`, `sum(increase(cs_bucket_overflowed_total[1h]))` |
| Parser and node hits, per minute | Prometheus | `sum(rate(cs_parser_hits_total[5m]))` and `sum(rate(cs_node_hits_total[5m]))`, both ×60; the two rates differ about 12×, so the parser line sits on the right axis |
| LAPI requests, by route, per minute | Prometheus | `rate(cs_lapi_route_requests_total[5m])`, by `route`; the bouncer's heartbeat is `/v1/decisions/stream` and `/v1/heartbeat` |
| Heartbeat and CAPI pull age | Prometheus | current `time() - cs_machines_last_heartbeat_timestamp` table, joined to `kube_pod_info` for live agent/AppSec pods, plus the LAPI's own entry and `time() - cs_capi_last_pull_timestamp{type="lapi"}` (zero hidden); `max by (machine)` dedupes historical series |
| AppSec: the authentik host's WAF | Prometheus | `cs_appsec_reqs_total`, `cs_appsec_rule_hits` by `type`, `cs_features{feature="waf",type="appsec"}` |
| CAPI guard | Prometheus | `sum(homelab_crowdsec_capi_guarded_decisions)` (*guarded*, expected 0) and `sum(homelab_crowdsec_allowlist_items)` (*allowlisted*, expected 8, and 0 means the list is gone); the tile beside it explains both values and the runbook |
| Requests per host, 24 h | Loki | `{job="fluent-bit", source="accesslog"}` with `\| json`, grouped by `RequestHost` |
| Rejected share | Prometheus | `traefik_router_requests_total`, 4xx over all, 15-minute rate |
| Top addresses refused | Loki | the same access stream, `DownstreamStatus` 401–499, grouped by `ClientHost` |
| Sign-in outcomes | Prometheus | `homelab_authentik_signins_15m` and `_24h`, by `outcome` |
| Requests by host and status, 15 m | Loki | the access stream, grouped by `RequestHost` and `DownstreamStatus` |
| Host firewall blocks | Loki | `{source="journal", unit="kernel"}` filtered to `UFW BLOCK` |
| Which scenarios and countries are banned now? | Prometheus | `sum by (scenario, country) (homelab_crowdsec_local_decisions_active)`, `crowdsecurity/` stripped from the scenario; the constant `origin` column is excluded |
| Where did local alerts come from in the last 24 h? | Prometheus | `sum by (country) (homelab_crowdsec_local_alerts_24h)` on a Geomap; Grafana's Countries gazetteer places the ISO two-letter codes, marker size and colour follow the count (green < 10, orange 10–49, red 50+), and `unknown` is omitted |
| Which cities sent alerts in the last 24 h? | Loki | `topk(10, sum by (city) (count_over_time({namespace="security", container="exporter"} \| json \| event="alert" \| city != "unknown" [24h])))` |
| What did local alerts and decisions do recently? | Loki | `{namespace="security", container="exporter"} \| json \| event=~"alert\|decision"`, fields extracted from each JSON line, columns ordered `when, scenario, action, country, city, address` and sized so long names fit |

Every access-log query names `source="accesslog"`. Without it the selector also matches the router's
own stdout — 28,883 lines against 3,148 access lines in the same 24 hours on 2026-11-25 — and `| json`
answers a parse error for the mixed set.

## The CrowdSec row

The six panels answer one question the first row cannot: whether the detector is still looking. Four
things about the data are worth knowing before changing them.

- **The machine list keeps its dead.** `cs_machines_last_heartbeat_timestamp` is a gauge per machine
  the LAPI has ever registered, and removing a pod does not remove its entry. On 2026-12-11 two agent
  pods removed the day before still sat in it, 16 hours stale; a panel of every age would show two
  permanently red lines, and a rule on it would page once per rollout. The heartbeat panel and the
  rule therefore join the metric to `kube_pod_info{namespace="security"}` on the pod name and keep
  only machines whose pod is running, plus the LAPI's own entry by name — its machine name is not
  its pod name (`crowdsec-lapi-<hash>-<hash>` is stored in the LAPI's database and survives the pod
  that created it).
- **The CAPI pull is a two-hour clock.** `cs_capi_last_pull_timestamp{type="lapi"}` advances every
  7200 s exactly — nine pulls over three days measured between 7199.8 and 7200.3 s — so the age
  climbs from 0 to 7200 and resets, and the rule's threshold is 9000 s: a missed pull, not a slow
  one. The panel is a current-value table rather than a time series: mixing the 7200 s sawtooth with
  sub-300 s heartbeats squashed the heartbeat lines, and a restarted LAPI's zero timestamp drew a
  57-year spike. The table hides the zero until the next pull. A restarted LAPI reports `0` until its own first pull — it skips a pull whose predecessor is
  under 1 h 30 old and schedules the next in 1 h 57 m — so `SecurityHeartbeatStalled` counts a zero
  only once the pod is 2.5 h old. It did not on 2026-12-12: a 21:36 restart fired the alert at 21:42
  and pulled at 23:33. The agents' and the AppSec pod's series of the same metric read `0`; only the
  LAPI pulls.
- **The bouncer has no heartbeat timestamp.** Its listener on `streaming:60601` publishes only
  `fw_bouncer_banned_ips`, `_processed_*` and `_dropped_*`, so "how long since its last poll" cannot
  be computed. Its heartbeat is its request rate, on the LAPI-requests panel and in
  `SecurityBouncerStalled`.
- **The WAF counts one host.** Phase one attaches the Traefik plugin to the authentik route only, so
  every `cs_appsec_*` number is authentik sign-in traffic on `nuc0`'s pods. `cs_appsec_rule_hits` is
  split by `type`: `outofband` rules (the CRS set) alert and never block, `inband` rules (virtual
  patching and generic signatures) also block. The AppSec pod's `cs_features{feature="waf"}` reads 1
  while it runs; the LAPI's and the agents' own series read 0, which is why the running-state query
  names `type="appsec"`.

`SecurityHeartbeatStalled` (2026-12-11) is the rule that reads the same two ages: a live machine's
heartbeat older than 300 s, or a CAPI pull older than 9000 s, both relabelled with `machine` so the
message says which stopped. The CAPI term reads a zero sample only while the LAPI pod is under 2.5 h
old, so a restart is not a missed pull (2026-12-12). It fires into `homelab-core-fast`, `severity: critical`, `for: 5m`, with
`noDataState: OK` — a family that disappears is `SecurityStackBlind`'s case.

## The CrowdSec detail row

The four panels answer which scenarios and countries are active, where local alerts came from
(a world map of source countries and a top-10 city table in 24 h), and recent local alerts and
decisions with their actions. The map uses the ISO two-letter `country` label GeoLite2 supplies;
Grafana resolves it through its Countries gazetteer, so no coordinates live in the exporter. The
cities and the recent table read the exporter's Loki lines because a city and an address are unbounded
labels and must not enter Prometheus. The read
path is the exporter and the LAPI: the exporter logs in
to the same LAPI as `security-exporter`, reads
`/v1/alerts?since=24h&include_capi=false&limit=1001` and
`/v1/alerts?include_capi=false&has_active_decision=true&limit=1001` (1,000 rows, refusing past that
rather than undercounting, keeping the last detail snapshot on overflow), and publishes two bounded
Prometheus families plus their always-present `_total` gauges and one JSON line per alert and active
decision for Loki. Measured on
2026-12-15 against 182 local alerts and 31 active local decisions: 18 scenario/origin/country
combinations, 14 countries, and 50 MiB max RSS with the city database open, inside the 128 MiB limit.
The addresses and cities never enter a Prometheus label. The city lookup is by the alert's address in
the official `GeoLite2-City.mmdb` from the pinned CrowdSec image; the source's own `cn` and
coordinates are the fallback country and the cross-check. One trap: the exporter logs the 24-hour
window again when its process starts, so a restart can double a Loki-side count until the old lines
leave the 24 h window; Prometheus-side counts are recomputed each poll.

## The danger state

`2 = alerting, 1 = watch, 0 = calm`, and each of the three was read on the screen once when the panel
was created:

- **2** — more than 20 decisions created here in an hour, the posture counts moved, the security
  pipeline is blind, or refusals above 85 % of everything. Proved by stopping the detector for real:
  `kubectl -n security scale deploy/crowdsec-agent --replicas=0` took the tile red within a minute of
  the agent's series going stale, and scaling it back turned it orange again.
- **1** — a ban this installation created is active, or more than 20 failed sign-ins in 15 minutes.
  Live at creation: three bans were in force. The blocklist's size is deliberately not a term; it is
  true whenever a blocklist exists, so it made calm unreachable.
- **0** — none of the above; the ban term was neutralised and the tile read green.

The first version's top term counted `ALERTS{alertname=~"Security.*"}` and was dead on arrival:
Grafana evaluates every rule in this cluster, so Prometheus's `ALERTS` family does not exist and that
term could never be true. It was replaced by the three signals the rules are written on, which is why
the red state above was proved by a real cause rather than by a probe.

85 % is the top of the measured hourly band (0.33–81.13 % over 92 samples, 2026-11-21 to 2026-11-25)
plus a margin. A 20 % threshold was measured against and dropped: 42 of those 92 hours sat above it,
because routine bot bursts against the public names push the share to 60–80 % without anything being
wrong.

## What the panels do not say

- **Top addresses refused is who was *answered* 401–499, not who the bouncer dropped.** A dropped
  request never reaches Traefik, so it has no line in the access log. The exact ban list is
  `cscli decisions list`, and the count is the *local bans* row of `Bans active`; the *blocklist*
  row beside it is the CAPI set, not this installation's decisions.
- **Sign-in outcomes carry no address.** The exporter reads authentik's event API and publishes a
  count per outcome; it never publishes who. `homelab_authentik_signins_15m_by_source`, added for the
  success-after-a-burst rule, is not the exception it looks like: its `source` is a salted hash of the
  address, the salt is a Secret, and the panel still shows no address — reading one back is a lookup,
  not a field.
- **The world map places local alerts only.** `homelab_crowdsec_local_alerts_24h` counts local
  alerts, not the shared CAPI blocklist. `unknown` addresses are left off; marker size duplicates
  colour so the count reads without colour alone (green < 10, orange 10–49, red 50+).
- **The posture tiles are expected constants, not a judgement.** 73 routes, 0 ungated, 9 public hosts
  and 9 privileged controllers were read from the cluster on 2026-11-25; the privileged count was read
  again on 2026-11-26 at 8, and 7 once mktxp's flag is dropped. A tile that moves is a change
  to the cluster, and `SecurityExposureDrift` is the rule that says so.

## Restoring after a wipe

```bash
set -a; . ~/.config/secrets/homelab.env; set +a
B=https://grafana.kub.internal
CA=~/.config/secrets/kub-local/local-ca.pem

curl -s --cacert "$CA" -X POST -H "Authorization: Bearer $GRAFANA_TOKEN" \
  -H 'Content-Type: application/json' --data @dashboard.json "$B/api/dashboards/db"
```

The `folderUid` in the body is the folder the screen belongs to; the folder itself has to exist first.
`overwrite: true` makes the call idempotent, so restoring over an edited copy is the same command.
