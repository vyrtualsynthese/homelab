# Dashboards: the fifteen Homelab screens

> **In one line.** The fifteen Grafana dashboards in the `Homelab` folder, what each is for, and the API
> calls that change one.
>
> **Use it when** you need to know where to look, are adding or editing a panel, or are explaining why
> a dashboard is not in git · **Verified** 2026-12-17 · **Kind:** reference
>
> **Sources** `cluster/helm/monitoring/grafana/export/traefik/` and `cluster/helm/monitoring/grafana/export/security/`,
> the two snapshots in git and nothing that applies them; the live Grafana instance and its Prometheus
> and Loki datasources, read through the HTTP API on 2026-11-21, 2026-11-25, 2026-12-10,
> 2026-12-11, 2026-12-15, 2026-12-16 and 2026-12-17.

## Dashboards

All fifteen live in the **Homelab** folder, created through the HTTP API. Health, Applications,
Backups, Logs, Media, Showcase and Cloud were moved in from the default `General` folder on
2026-12-10, so the MCP service account's `dashboards:read` on `folders:uid:homelab` covers every
screen:

| Dashboard | uid | Panels | Purpose |
|---|---|---|---|
| Homelab · Health | `homelab-health` | 12 | First look, in three rows: three counts, firing alerts, crash loops and restarts; then workloads; then capacity and errors |
| Homelab · Applications | `homelab-applications` | 9 | Debug one namespace: replicas, pods, CPU, memory, restarts, claims, dead exporters, recent errors |
| Homelab · Platform | `homelab-platform` | 15 | Nodes, control plane and Prometheus when the problem is not an app |
| Homelab · Network | `homelab-network` | 9 | Switches: reachability, CPU temperature, SFP faults, throughput, port errors, optics and linked ports; a closing row for each Pi-hole client's query rate |
| Homelab · Logs | `homelab-logs` | 8 + rows | Volume, errors and warnings by container, log volume by node, ingest rate, compression and rejected writes, live stream |
| Homelab · Disks | `homelab-disks` | 6 | SMART per drive: three counts, then the fleet table with verdict, life, temperature and sectors, then the two trends that move (temperature, reallocated and pending) |
| Homelab · Showcase | `homelab-showcase` | 27 | Presentation screen to talk through: the rack, six headline numbers, containers per namespace, traffic, the machines, storage, the GPU, the house's own day (DNS, blocking, devices, internet), reliability, the AI gateway, and a closing note on how it is built |
| Homelab · Media | `homelab-media` | 9 + rows | Media stack: app health issues, queues, missing items, indexers, release intake, qBittorrent transfer, Plex sessions and library |
| Cloud | `cloud-services` | 6 | Internet-facing side: endpoints answering, DNS checks passing, days to the earliest certificate, per-probe success and latency, every check in one table |
| Homelab · Backups | `homelab-backups` | 7 | Backup health: stream age, repository size, snapshot count, each server's etcd upload age, the second copy's age, estimated monthly cost, failed jobs |
| Homelab · Traefik | `homelab-traefik` | 14 + rows | The router in front of everything: traffic by router and by entry point, status classes, p95/p99, 5xx share, bytes and open connections by entry point, failed and slow requests from the access log, the certificate store, config reloads, the CrowdSec plugin's load failures, scrape health |
| Homelab · Security | `homelab-security` | 21 | Danger state, bans, posture; the CrowdSec detector's own decisions, alerts, hits, LAPI callers, heartbeat table and WAF; the CrowdSec detail row (bans by scenario and country, a world map of alert origins, top cities in 24 h, recent alerts and decisions); the CAPI guard on the LAN; volume, rejected share, top addresses, sign-in outcomes, host blocks |
| Homelab · LiteLLM | `homelab-litellm` | 13 + rows | Model gateway and inference: failed-request share, request rate by lane, p95/p99 request latency and time to first token, fallbacks and cool-downs, deployment failures, spend and tokens by lane and wallet, gateway warnings and errors |
| Homelab · Minecraft | `homelab-minecraft` | 13 + rows | Game server health: players, status, response time, TPS/MSPT, heap and GC, container CPU/memory, storage backing `/data`, restarts |
| Homelab · Quota and credits | `homelab-quota` | 19 + rows | Remaining LLM provider quota, credit and GitHub Actions minutes: OpenCode Go rolling 5-hour, weekly and monthly percent used; CommandCode 5-hour and weekly limits and remaining monthly, purchased and free credits; DeepSeek USD balance, granted and topped-up split and availability; GitHub Actions included minutes used and paid minutes; scrape health and data age |

On 2026-12-10 the watched screens were brought back to the skill's panel budget: Health reads as
three labelled rows (needs attention, workloads, capacity and logs) with three panels each, Showcase is
nine panels in three groups, Platform names its five rows, and the Applications, Media and Network
rows were rebalanced to three. The count tiles gained a unit, `CPU per pod` says it is in cores, and
Disks' *Failing now* now renders `0` instead of *No data* when every drive is healthy.

The old `homelab-investigate` was replaced by `homelab-platform` on 2026-11-12: its workload
row duplicated the new Applications dashboard, and its node/control-plane/Prometheus panels are
what Platform keeps. Tables that combine several instant targets join their frames on a key built in
PromQL: `label_join` copies the row's identifying labels into a `key` label, every query carries it,
and one `joinByField` on `key` merges the frames. `labelsToFields` + `merge` is not a join — it
concatenates the frames and keeps only the first target's value field — and a plain multi-query table
shows only the first frame and leaks Kubernetes metadata columns. Legend names come from the
`node` label, with `instance` mapped for `rbp0`/`rbp1` (they have no `node`).

Media panels name their series from `app_kubernetes_io_instance`, not `pod`, because a pod name
changes on every restart. `Missing per app` is a table with an `app` column: as a bargauge its
bars were named from the raw label set (`{app_kubernetes_io_instance="sonarr"}`), because an
instant query returns one frame per series and the datasource sets `displayNameFromDS` from the
labels, which overrides `legendFormat`. `Playback bandwidth` is blank while nobody streams:
`plex_session_bandwidth_kbps` is only published during playback, and a zero would be a lie.

**Homelab · Network** was added on 2026-11-18 because mktxp had been publishing
838 series for two switches that no dashboard read. It is a separate screen
rather than a row on Platform: Platform already carries 15 panels, and the
switch views answer a different question (what is plugged into what, and is the
optic healthy). Four counters on top, then throughput, the ports that moved
errors, the SFP inventory with its two fault bits, and the ports that have a
link. It names the switches from `routerboard_address`, because the RouterOS
identity strings are `CR326` and the default `MikroTik`. An empty "errors and
drops" table is the healthy state, not a broken panel.

A **DNS clients** row was added on 2026-12-11 (card #1450): one timeseries,
`topk(10, pihole_client_queries_per_minute)` by `client` and `job`, with dashed
thresholds at 5000 and 10000. It is on Network, not Showcase, because the series
carry client addresses and the Showcase screen is the one shown to visitors.
The legend is a bottom table with last and max; the figure lags one to two
minutes because FTL flushes its database once a minute, which the panel
description says.

**Homelab · Logs** gained a "Storage and writes" row the same day: ingest bytes
per day, the chunk compression ratio, and rejected writes in 24 h. They exist
because Loki and Grafana only became scrape targets then, and the numbers answer
whether the 20 GiB claim will hold the 30-day retention (it will, with room:
[`metrics.md`](metrics.md#storage-and-retention)).

**Cloud** was added on 2026-11-20, when the public names got a prober
([`runbooks/cloud-monitoring.md`](../runbooks/cloud-monitoring.md)). Six panels answer "is the
internet-facing side healthy, and what needs attention?": three numbers on top — endpoints answering
of 3, DNS checks passing of 22, days to the earliest certificate — then `probe_success` and
`probe_duration_seconds` per endpoint over 24 h, and an `Every check` table listing one row per probe
with failures first. That table is the panel to read when a `CloudDnsCheckFailing` message names a
zone, a check and a server. The two denominators in the top-row titles are written into those titles
by hand, not computed by a query: adding a target means editing the title as well.

**Homelab · Traefik** was added on 2026-11-21, and it closed a hole rather than adding
convenience: none of the ten dashboards that existed that morning read a single `traefik_*` series, so
a router that stopped answering was visible only through the app behind it. The `/metrics` endpoint
that had been answering `404` since the 2023 install ([audit page](../audit/traefik-2026-11-21.md),
board card 531) went unnoticed for the same reason.

Four rows: traffic per router, traffic per entry point and by status class; latency and errors; bytes
and open connections; health. A fifth, *Request record*, was added on 2026-11-22 when Traefik got an
access log: *Failed requests (4xx/5xx)* and *Requests slower than 1 s, by router* read Loki rather
than Prometheus. The path and the query string are absent from those lines by design, so the panel
names the router, not the URL; the hostname and the backend's pod address are still in a line. Why,
and what each panel expects, is in
[observability-conventions.md](../observability-conventions.md#what-the-router-logs). `Requests per second by entry point` exists because
`metrics.prometheus.addEntryPointsLabels` was turned on on 2026-11-22
([traefik-release.md](../runbooks/traefik-release.md#the-37-configuration-audit-2026-11-22-revision-12)):
before that, `traefik_entrypoint_requests_total` did not exist. It separates plain HTTP (redirects)
from TLS, Minecraft and the scraper when a router panel says traffic stopped but not where. The latency row is new data, not a new view — the p95 and p99 (the response time under which
95 and 99 of every 100 requests fall) only exist because Prometheus stopped dropping
`traefik_.*_bucket` and the release widened the buckets that day, so their history starts on
2026-11-21 and the 1 s alert threshold was chosen the same evening, against the hours that existed.
`Certificates in the store` lists **every** certificate
Traefik holds, which includes the eighteen names no route serves any more: they renew like the rest
until card 543 removes them, so a short list is not the healthy state here. The three counters
on the right watch the parts that fail silently: a config that stops reloading keeps serving the last
good one, so the age of the last successful load is the only early sign.

On 2026-12-10 the Playwright render pass found two panels that had stopped painting — the entry-point
line (its `$__rate_interval` resolved empty) and the certificate table (it filtered on `Value #A`,
while Grafana 13 supplies `Value`) — and both were fixed.

A **second pass the same day** read all twelve against the skill again and changed what the first one
had not reached:

- Applications, Backups and Security had no row headers, and Logs declared its rows in an order its
  grid positions did not follow. Every screen now carries one named row per idea, in render order,
  three panels wide at most.
- Cloud's `DNS checks passing` tile turned green at **28** while the zones publish **22** checks, so
  it could never be green; the threshold and the description are now 22.
- Media's `qBittorrent` stat mixed bytes per second, a count and a byte total under one `none`, and
  Platform's CPU sensor carried the alert rule's 80 °C line although `streaming` runs its k10temp at
  81–91 °C by design. The stat carries per-series units; the sensor's chart is green to 90 °C and red
  at 95 °C, with the rule left as it is. Traefik's latency and 5xx-share charts carry the 1 s and
  10 % the rules use, and Disks' temperature chart carries the 55 °C drive threshold.
- Network's throughput panel had no legend, so its two lines were named from the raw metric; it now
  reads `rx CRS326` and the like from the label the query already set.
- Showcase's six numbers are set at 42 px, the size that holds up at television distance.
- Disks' *Life left* trend repeated the Fleet table column for column and is gone, which takes the
  screen from seven panels to six.
- Every panel description that was empty now says what the number is and what an empty panel means.

A **render pass then caught four panels that had stopped telling the truth**, which no query check
would have shown:

- `Cloud · Every check` had no result column: the filter and the rename both looked for
  `Value #A`, while a single-target table names its value field after the metric. It reads the
  metric name now, and the 1/0 is back with its green/red text.
- `Platform · API and etcd latency` averaged **37 s**, because five-minute WATCH requests were in the
  same mean as the 40 ms GETs. The API term now excludes WATCH and CONNECT and reads 8 ms, beside
  etcd's 5 ms.
- `Traefik · Failed requests` and `Security · Host firewall blocks` printed the raw JSON envelope.
  Both now format the line: client, host and status for the router; node and UFW message for the
  firewall.
- `Disks · Fleet` showed 14 of 18 drives; the table is tall enough for the whole fleet, and the two
  trend charts sort their legends by maximum, so the hottest drive and the one with 77 reallocated
  sectors are at the top instead of buried in 18 rows.
- Restart counts stop at the whole event (`12`, not `12.2`), and the showcase canvas labels fit
  inside their boxes.

**Both Network tables were repaired on 2026-12-10.** *SFP modules* and *Ports linked* had dropped
every value column after the first: `labelsToFields` + `merge` kept only the first target's frame.
Each query now tags its series with a `key` built by `label_join` from `switch` and `name`, and one
`joinByField` on that key merges the frames — the recipe the *Security · Sign-in outcomes* panel
already used on a single label. The Ports join is inner, so a port that is down does not appear as a
blank row, and both tables are full width because eight SFP columns do not fit in half a screen.
Rendering `homelab-network` shows the five modules with the one optical module's 850 nm wavelength and
zero on both fault bits, and all 13 linked ports on both switches with their speed and duplex.

**Showcase is the board to present the homelab with**, rebuilt on 2026-12-10 at the operator's request and twice revised. It carries no media-stack content by request, and it is deliberately longer than one screen: it is walked, section by section, rather than glanced at, so the 6–9 panel budget the other screens follow does not apply to it.

Eleven sections, twenty-seven panels:

1. **The rack** — a canvas drawing Internet → Router → Switch → the six machines, each box bordered and faintly filled in its role's colour (storage teal, media and GPU amber, apps blue, control plane slate, the edge Pis green), with a title strip above.
2. **At a glance** — six numbers in one strip: machines online of six, containers running, Argo CD Applications, Services, drives healthy of eighteen, bytes stored.
3. **What runs here** — running containers per namespace, the ten busiest, which is the answer to "what does it actually run?".
4. **Network** — traffic in and out of the house, download and upload in fixed colours.
5. **The machines** — processor load and memory available per host.
6. **Storage** — used against free as a donut, and the fullest filesystem on each machine.
7. **Graphics** — GPU utilisation and temperature as two large radial gauges.
8. **The house today** — the daily life of the house rather than the cluster: names the two Pi-holes resolved since midnight, adverts and trackers the filter refused, distinct devices that asked, the share of the last day the public names answered their probes, and the day's DNS activity as a line. It is the section a non-technical audience asks about.
9. **Reliability** — days up, apps crash-looping, days before the soonest certificate expires.
10. **The AI gateway** (added 2026-12-16) — requests and tokens processed in the last 24 hours, and a bar gauge of requests by lane. It reads the same `litellm_*` metrics as Homelab · LiteLLM but speaks in the house's terms rather than the gateway's: tokens are glossed as roughly how much text the assistant read and wrote, and lanes are named for the work they do (build, review, deep, title, summary, opus).
11. **How it is built** — a short text panel: K3s on six machines, git as the only way in, encrypted backups to two French providers.

The plain-language filter is the point: section titles say what a person sees ("The machines", "What runs here"), the gauges carry their thresholds visibly, and the numbers that would only mean something to an operator (queue depths, restart counts, error rates) stay on Health and Applications. Every panel carries a description that explains its number in one sentence, for the tooltip and for whoever is talking.

Neither pass touched a query; the measured bands and thresholds in [`alerts.md`](alerts.md) stand.
One data problem the second pass found is not a dashboard defect: the bouncer's metrics endpoint,
`streaming:60601`, answers nothing, so `fw_bouncer_banned_ips` is absent and *Bans active* shows
*local bans* beside a blank *blocklist*. The panel renders the gap truthfully; `ScrapeTargetDown` is
firing for it.

All fifteen refresh on a one-minute cadence or faster — Traefik every 30 s, the rest every 1 m — and
hold a 6 h–24 h default range, except Homelab · Backups: it refreshes
every 30 minutes over 7 days, because a backup ages in hours and the panels read the verifier's
nightly log lines rather than a scrape, and Homelab · Quota and credits: it refreshes every 5 minutes,
because its provider numbers update every 15 minutes or every hour, and its panels read
`last_over_time(...[2h])` so a value stays visible between scrapes despite Prometheus's 5-minute
lookback delta.

The dashboards are not in git: they live in Grafana's database, and the API is how they change.
That database is no longer a single copy — the `grafana` claim is one row of the nightly
`nodes-nas` backup — but the row holds a database, not a reviewable diff, so a dashboard change is
still described here and applied through the API.

**Two exceptions, and both are copies, not sources.** Homelab · Traefik and its four rules are
exported to `cluster/helm/monitoring/grafana/export/traefik/` on 2026-11-21, and Homelab · Security to
`cluster/helm/monitoring/grafana/export/security/` on 2026-11-25: each `dashboard.json` is a
ready-to-post API body and each `rules.json` the rules as the API returns them. Both dashboards were
re-exported after the second 2026-12-10 pass, and the security one again on 2026-12-11 when the
CrowdSec row was added, on 2026-12-12 with the CAPI guard, on 2026-12-15 with the CrowdSec detail
row, and on 2026-12-16 with the world map and readability pass, so the copies at versions 18 and 31
match the database. They are a snapshot to
read in a pull request and to restore after a wipe. Nothing applies either copy, no
sidecar or configmap reads them, and editing them changes nothing in Grafana — the database stays
authoritative for every dashboard and every rule, including these.

**Homelab · Backups** was added on 2026-11-20 with the backup work. Three of its panels read
Prometheus (`kube_cronjob_status_last_successful_time`, `kube_job_status_failed`) and four read the
verifier's log lines in Loki: `{namespace="backup"} | logfmt`, unwrapping `bytes`, `snapshots` and
`age_h`. The stream name cannot come from a CronJob label: kube-state-metrics
does not expose custom labels on `kube_cronjob_status_last_successful_time`, so it is derived from the
job name with two `label_replace` calls (`backup-node-nas` → `nodes-nas`, `backup-nfs` → `nfs`). The
cost panel is arithmetic on the measured size — the 10.2 GB the verifier reports at €7.10 per
TB-month — not a bill, and it is the number to watch: a stream that grows by an order of magnitude is
a media directory added to a row by mistake, which is what `budgetGiB` and the verifier already fail
on. Since 2026-12-10 it also carries the second provider: the same four cluster streams' bytes at
Scaleway's €0.01606/GB-month, which is €0 today and stays inside the 75 GB free tier even at every
stream's budget.

**Second copy · age since last success** was added on 2026-12-10 with `BackupCopyStale`. It is a
one-row table reading the `backup-copy` CronJob's own last-success timestamp, because that job copies
all four cluster streams or fails: one number names the whole second copy. A per-stream age would need
a reader of the Scaleway repositories — restic through rclone, with the mirror's own password — and
nothing has one; the job's log names the stream that failed when the rule fires.

## Homelab · Security

**Homelab · Security** was added on 2026-11-25 with the detection work, and it is the screen to open
when the question is "is anything happening?" rather than "is anything broken?". Twenty-one panels
in seven named rows: the **danger state** and **bans active** (both values named) in the top row, the
**posture** counts beside them; then the **CrowdSec** row, added on 2026-12-11, which reads the
detector itself; then the **CrowdSec detail** row added on 2026-12-15 (below), including the world
map added on 2026-12-16; then requests per host over 24 h, the rejected share over time, the top
refused addresses, sign-in outcomes by result, requests by host and status over 15 minutes, the host
firewall's `UFW BLOCK` lines, and the CAPI blocklist guard under its own row with an explanation
panel beside the two tiles.
The danger state is one expression, not six, because a Grafana target reads one datasource — the rejected
share therefore comes from Traefik's own counters rather than the log, which is the same number in one
query.

```promql
# 2 = alerting, 1 = watch, 0 = calm. `bool` on every comparison, each term
# `or vector(0)` so a missing family counts as false, then clamp_max: a sum.
clamp_max(
    2 * (delta(sum(cs_active_decisions{origin="crowdsec"})[1h:1m]) > bool 20 or vector(0))
  + 2 * (count(homelab_security_ungated_routes > 0)
         or count(homelab_security_public_hosts != 9)
         or count(homelab_security_privileged_workloads != 7) or vector(0))
  + 2 * (((time() - homelab_security_exporter_last_success_timestamp_seconds > 600)
          or absent(homelab_security_exporter_last_success_timestamp_seconds)
          or absent(fw_bouncer_banned_ips) or absent(cs_active_decisions)
          or absent(cs_parser_hits_ok_total)
          or (sum(kube_daemonset_status_number_ready{namespace="security",daemonset="crowdsec-agent"})
              != bool sum(kube_daemonset_status_desired_number_scheduled{namespace="security",daemonset="crowdsec-agent"}))
          or sum(absent(kube_daemonset_status_number_ready{namespace="security",daemonset="crowdsec-agent"}))
          or sum(absent(cs_features{feature="waf",type="appsec"}))
          or vector(0)) > bool 0)
  + (sum(cs_active_decisions{origin="crowdsec"}) > bool 0 or vector(0))
  + (100 * sum(rate(traefik_router_requests_total{code=~"4.."}[15m]))
      / sum(rate(traefik_router_requests_total[15m])) > bool 85 or vector(0))
  + (sum(homelab_authentik_signins_15m{outcome="failure"} > bool 20) or vector(0))
  + (sum(homelab_crowdsec_capi_guarded_decisions) > bool 0 or vector(0))
  + (sum(homelab_crowdsec_allowlist_items) != bool 8 or vector(0)),
  2)
```

**Level 2 means act now**: more than 20 decisions created here in an hour, the posture counts moved,
the security pipeline is blind (the exporter stale or a family it publishes gone, the AppSec scrape
gone, or one agent pod of the `crowdsec-agent` DaemonSet not ready), a CAPI decision covers the LAN or
the `homelab-lan` allowlist is not 8 entries, or refusals above 85 % of
everything. **Level 1 means watch**: a ban this installation created is active, or more than 20
sign-ins failed in 15 minutes.

**The CrowdSec row** (2026-12-11) is the detector's own view, six panels under the header, because the
first row's tiles say whether the cluster is under attack and nothing said whether the detector was
still looking. *Active decisions* is a table by scenario and origin — the `CAPI` rows are the shared
blocklist and the local rows are the bans a person acts on — and *Alerts and bucket overflows* reads
the two counters per hour. *Parser and node hits* is two totals — parser hits and node hits a minute,
the parser line on a right axis because the rates differ about 12× — so an agent that stops reading its
source shows as a fall. *LAPI requests* is by route, and it carries the bouncer's
heartbeat: the firewall bouncer exposes no timestamp of its own, only request and packet counters, so
its liveness is the `/v1/decisions/stream` and `/v1/heartbeat` rate the rule
`SecurityBouncerStalled` already reads. *Heartbeat and CAPI pull age* is the one panel with a trap:
the LAPI's machine list keeps an entry for every pod that ever registered, and two removed agent pods
sat 16 h stale on 2026-12-11, so the query joins `cs_machines_last_heartbeat_timestamp` to
`kube_pod_info` and keeps only machines whose pod is running, plus the LAPI's own entry by name
because its machine name is not its pod name. It is a current-value table, not a graph: mixing the
CAPI pull's 7200 s sawtooth with sub-300 s heartbeats squashed the heartbeat lines, and a restarted
LAPI's zero timestamp drew a 57-year spike. The table hides the zero until the next pull, dedupes
machines with `max by (machine)`, and shows human-readable durations; the normal CAPI pull age
climbs to 7200 s between pulls (measured across nine pulls over three days, 7199.8–7200.3 s). *AppSec* is the WAF on the authentik host — the plugin is attached to that
route only — split by out-of-band (alert) and in-band (block) rule hits, with the component's
`cs_features{feature="waf",type="appsec"}` line on the right axis as the running state. The rule the
row exists for, `SecurityHeartbeatStalled`, reads the same heartbeat and CAPI ages as an alert.

The CAPI blocklist's size is **not** a term. Until 2026-12-04 one was
`sum(fw_bouncer_banned_ips) > bool 0`, which is true for as long as a blocklist exists — about fifteen
thousand entries — so the tile could never show calm. The *Bans active* panel now carries two named
values for the two sets: *local bans* (`cs_active_decisions{origin="crowdsec"}`, the decisions this
installation made) and *blocklist* (`fw_bouncer_banned_ips`, the kernel set the CAPI pull fills). The
agent-readiness term was added the same day, after one agent spent forty hours dead while this tile
stayed green: the AppSec pod publishes `cs_parser_hits_ok_total`, so the family-level `absent()` could
not see a single missing agent. The recovery is in
[`runbooks/crowdsec.md`](../runbooks/crowdsec.md#an-agent-that-will-not-start).

The AppSec term joined on **2026-12-10** (card #1239), for the same reason as `SecurityStackBlind`'s:
the middleware is fail-open, so a dead `crowdsec-appsec` blocks nothing and refuses nothing — the
tile stayed at 1 with the WAF off. It is `sum(absent(cs_features{feature="waf",type="appsec"}))`, and
the `sum` is the whole trick: `absent()` on a selector returns a series carrying that selector's
labels, and a labelled series does not join an arithmetic `+` whose other terms are label-free — it is
dropped, so the term would be silently ignored and the tile would keep its old value. The sum over the
one-element vector drops the labels and the term counts. (Written the other way round, without the
group's `or vector(0)`, the dropped term leaves the sum empty and the tile shows no value at all; it
was written that way first and the tile went blank, which is how the trap was found.)

**The `homelab-lan` guard joined on 2026-12-12** (card #1558), and it is the one term that is not
about the detector's health: `sum(homelab_crowdsec_capi_guarded_decisions) > bool 0` fires when a CAPI
decision covers an address the centralized allowlist protects, and
`sum(homelab_crowdsec_allowlist_items) != bool 8` when the list that filters
the blocklist has left its measured size. The *CAPI guard* panel under the CrowdSec row shows the two
raw numbers and turns them red when they leave their expected values: **guarded must be 0** (no CAPI
decision covers a LAN address, so 0 is the healthy reading), and **allowlisted must be 8** (the list
has left its measured size, and 0 means it is gone). A text panel beside it states both expectations
and points to the CrowdSec runbook. The exporter reads them from the LAPI with a machine credential, and the ranges it
compares are the list's own entries — a second copy in the chart would be the drift this watches for.
Both comparisons are `bool` because the failure to catch is a missing list: it reads 0, and a plain
`0 != 8` would return 0, which the tile reads as calm. The rule itself adds the two halves rather than
`or`-ing them, for the same trap one level up: two `sum()`s carry the same empty label set, and `or`
stops at the first *defined* operand. The family is also in `SecurityStackBlind`'s `absent()` list, so
a guard with no machine credential shows here as alerting rather than calm.

The two DaemonSet terms were rewritten in the same change, and one of them was wrong in a way that
mattered. The `absent()` over the ready count carries `namespace`/`daemonset` too, so it had the same
label trap — the agent outage those terms exist for would have been dropped from the sum. The
comparison was worse: a plain `<` keeps the ready count as its value, so `0 < 2` — the whole DaemonSet
down — is a sample of `0`, which the tile read as calm. Both are now `sum(...)` and `!= bool`.

The first version had a top term that counted `ALERTS{alertname=~"Security.*"}` — and it was dead
on arrival. **Grafana evaluates every rule in this cluster**, so Prometheus's `ALERTS` family is
empty: the panel's term could never be true, and the tile's "alerting" state was proved with a
`vector(2)` probe rather than by a real rule. It now reads the signals the rules are written on, and
the `Alerting` state was then proved by stopping the detector for real — see the paragraph on
`SecurityStackBlind` in [`alerts.md`](alerts.md#alerting).

Three habits in the expression were found by running it, not by reading it. Every comparison is
`bool`: without it a filtered comparison keeps the sample it matched, so
`(sum(fw_bouncer_banned_ips) > 0) * 1` read `3` on the screen instead of `1`. The terms are
**added**, not `or`-ed: with `bool` a false term still returns a `0` sample, and `or` stops at the
first *defined* operand rather than the first *true* one, so the `or` chain answered `Calm` while
three bans were in force. And each term ends in `or vector(0)` so a family that has never been
scraped reads `0` instead of emptying the sum; `delta` on a subquery rather than `increase`, because
the decision count is a gauge.

**The CrowdSec detail row** (2026-12-15; map and readability pass 2026-12-16) carries the
per-alert and per-decision detail the CrowdSec row lacked. Four panels, one named row:
*Which scenarios and countries are banned now?* reads `homelab_crowdsec_local_decisions_active`
grouped by scenario and country (the constant `origin` column was dropped on 2026-12-16); the
**world map**, *Where did local alerts come from in the last 24 h?*, reads
`homelab_crowdsec_local_alerts_24h` by `country`; *Which cities sent alerts in the last 24 h?* and
*What did local alerts and decisions do recently?* read the security exporter's JSON lines in the
gated Loki store. The map uses Grafana's built-in Countries gazetteer to place the ISO two-letter
codes GeoLite2 supplies, so no coordinates are stored in the exporter; marker size and colour both
follow the count (green under 10, orange 10–49, red 50+), `unknown` is left off, and there is no
`topk` so no country is silently dropped. The recent table orders its columns `when, scenario,
action, country, city, address` and sizes them so long scenario names read in full. On the same pass,
*Bans active* got its two labels back while the blocklist stayed neutral grey, raw headers
(`RequestHost`, `DownstreamStatus`, `ClientHost`, `Value #A`) got plain names, and the CAPI guard
tiles were coloured by their expected values — see above.
The split is deliberate: Prometheus answers unauthenticated on the LAN, so a scenario, an origin and
an ISO country code are labels while an address and a city are not. The exporter already holds the
LAPI watcher credential; it reads the local alerts and active decisions from `/v1/alerts` for the
same poll as the CAPI guard and emits each new alert and active decision once as a JSON line (with
`cscli alerts list` / `cscli decisions list` as the truth). The city names come from the official
`GeoLite2-City.mmdb` already in the pinned CrowdSec image, copied into the exporter's emptyDir by
its `geoip-data` init container; a missing file leaves `city="unknown"` and never stops the posture
and CAPI reads. A pod restart re-emits the 24-hour alerts, so a count from the Loki side can double
until the old lines leave the 24 h window. No paging rule was added: the row is triage for a person,
and the existing danger state, CAPI guard and WAF panels keep their expressions; the operator's
undo and proofs are in [`runbooks/crowdsec.md`](../runbooks/crowdsec.md).

**Top addresses refused shows who was *answered* 401–499, not who the bouncer dropped.** A dropped
request never reaches Traefik and has no line in the access log, so an address that is banned and an
address that is merely being refused look the same in the log and not the same here. The exact ban
list is `cscli decisions list`, and the count is the *Bans active* tile's *local bans* row; the
*blocklist* row beside it is the CAPI set the kernel also holds, which is not an incident count. **Sign-in outcomes is a count
per result, never the address**: the exporter reads authentik's event API and publishes a total per
result, plus a per-source family whose `source` is a salted pseudonym — [the design](../superpowers/specs/2026-11-25-security-detection-design.md)
§6.5 says why the address itself stays out, and the salt is the difference between a pseudonym and a
spreadsheet lookup.

Both thresholds were measured on 2026-11-25, before either was set. The screen's nine panels and the
danger-state expression that reads these two numbers are described above; nothing here is a round
number chosen by feel.

**The rejected share** is the percentage of Traefik's requests that were answered `4xx`, by hour, from
`traefik_router_requests_total` — the same family the panel queries, so the check can be repeated by
anyone with the page open. The series is younger than the query: `traefik_router_requests_total` first
appears on 2026-11-21 18:39, when Traefik 3 replaced 2.11, and Prometheus keeps 90 days, so the
measurement covers **the whole life of the family** — 92 hourly samples, not the seven days the command
asks for:

```bash
curl -sG -H "Authorization: Bearer $GRAFANA_TOKEN" \
  "https://grafana.kub.internal/api/datasources/proxy/uid/PBFA97CFB590B2093/api/v1/query_range" \
  --data-urlencode 'query=100 * sum(rate(traefik_router_requests_total{code=~"4.."}[1h])) / sum(rate(traefik_router_requests_total[1h]))' \
  --data-urlencode "start=$(date -d '7 days ago' +%s)" --data-urlencode "end=$(date +%s)" \
  --data-urlencode 'step=3600'
```

The band ran from **0.33 %** to **81.13 %** (2026-11-22 11:00), with quartiles at 5.21 %, 17.16 % and
42.94 %. The danger state's threshold is **85 %** — the top of that band plus a margin of about four
points, and not the 20 % this work started from.

The 20 % was measured against and dropped, because it sits *inside* the normal band: **42 of the 92
hours were above it**, and those hours are the routine ones on a public address — a bot burst against
`ashuvidz`, `ashudev`, FreshRSS or thelounge answers 401–404 to 500–1,300 requests an hour and pushes
the share to 60–80 % without anything being wrong that a person would act on. A threshold that is true
half the time is not a signal. At 85 % the term speaks only when refusal is near-total: the forward-auth
gate answering everything with `403`, or an address flood drowning the legitimate traffic. The attack
with a name and an address is the *Top addresses refused* panel's job — it reads the log rather than a
share — and the rule that once paged on it, `SecurityAttackSustained`, was retired on 2026-11-26
because it only reported scanning CrowdSec had already banned.

**The silence gap** decides how long `SecurityStackBlind` waits before calling the pipeline dead. It is
measured on the same counter, at the finest window the scrape interval allows — the global interval is
1 m, so `increase(...[1m])` covers a single sample and answers nothing, and `2m` is the narrowest window
that returns a number:

```bash
curl -sG -H "Authorization: Bearer $GRAFANA_TOKEN" \
  "https://grafana.kub.internal/api/datasources/proxy/uid/PBFA97CFB590B2093/api/v1/query_range" \
  --data-urlencode 'query=sum(increase(traefik_router_requests_total[2m]))' \
  --data-urlencode "start=$(date -d '7 days ago' +%s)" --data-urlencode "end=$(date +%s)" \
  --data-urlencode 'step=120'
```

Across 2,740 two-minute windows (2026-11-21 17:57 → 2026-11-25 13:41) **not one held zero requests**;
the quietest held **4** and the median 8. At five-minute steps the answer is the same, so a
"two gaps of five minutes" rule would have been built on a rhythm this cluster does not have. The
observed gap is therefore **below the measurement floor**, and the rule waits **10 minutes**: five times
that floor, and still far shorter than an outage anyone would tolerate silently. Over the following
day the quietest ten-minute window actually observed held **50 lines** — more than the two-minute
rhythm extrapolates, because quiet stretches do not last ten minutes in a row.

## Homelab · LiteLLM

**Homelab · LiteLLM** was added on 2026-12-16 with the gateway, because the LiteLLM callback was
publishing metrics and logs that no panel or rule read. It is a triage board, thirteen panels in five
rows plus a log panel, with a 24 h default range because the gateway carries little traffic:

- **Needs attention** — failed request share over one hour, requests in flight now, and spend over
  24 hours. The failed-share tile is blank when no request arrived in the hour; the alert also
  requires 2 failures and 10 requests in 20 minutes, because one failure among a handful reads high.
- **Traffic and errors** — request rate by lane and failed request share over 20 minutes. The target
  is scraped every 5 minutes, so every rate uses a 20-minute window; the card's other option, moving
  litellm to the fast job, was not taken: 1,080 series at 1 minute would add about 14 samples/s to
  1,289 and the ticket lane does not need it. `litellm_proxy_total_requests_metric_total` already
  includes failed requests, so the share divides failed by total, not failed by failed-plus-total.
- **Latency** — request latency p95 and p99 beside time to first token p95 and p99, both from 20-minute
  rate windows. Whole-answer latency legitimately runs minutes on a streaming generation (measured p95
  median 60 s, peak 291 s over 24 h), so the latency alert reads time to first token instead; the
  total-latency panel is context.
- **Deployments and fallbacks** — successful fallbacks and cool-downs per 20 minutes, the fallback
  share of deployment attempts, and a one-hour table of deployment failures by lane, provider status
  and exception class. A free-twin 429 and its fallback are normal; the peak fallback share measured
  over 24 h was 53 %, which is why the alert line is 80 % with a 10-attempt floor.
- **Spend and tokens** — two tables by lane and the provider model that billed the work (the wallet
  hop), over 24 hours, zero rows hidden. LiteLLM's counters are in-process, so a pod restart resets
  them; `increase()` treats the reset as a counter reset and sums across it. The remaining key-budget
  gauge reads `+Inf` because no key has a budget yet, so no budget panel is drawn; the alert is
  dormant until one is set.
- **Logs** — the gateway's WARNING-and-above lines from Loki, `{namespace="litellm",
  container="litellm"} | detected_level=~"error|warn"`. LiteLLM runs at `LITELLM_LOG=WARNING`, so
  INFO request lines are not stored and the panel is sparse; the default 24 h range shows the
  occasional stack traces and SSO failures. A 6 h render window can legitimately be empty.

The tables use two `organize` transforms: rename the label columns first, then set column order by
the final names, because one organize applies index and rename in an order that left *Spend* and
*Tokens* off the phone-width view. Column widths fit a 390 px screen; a long exception class or
wallet model name truncates rather than widening the table. The board was rendered at 1600 px and
390 px on 2026-12-16.

## Homelab · Minecraft

**Homelab · Minecraft** was added on 2026-12-17 (card #420) with the beta server's
first metrics, because the `mc-monitor` sidecar and the TickScope plugin were
publishing series that no panel or rule read. It is a triage board: thirteen
panels in four rows (`Now`, `Tick health`, `Server resources`, `Containers`),
a 24 h default range and a 1 min refresh. The top row answers "is the server up
and ticking?"; the rows below explain a slowdown or a restart. Its one link
points at [`alerts.md`](alerts.md).

- **Now** — six stat tiles: players online
  `mc_players_online{job="minecraft-tickscope"}`; server status
  `minecraft_status_healthy{job="kubernetes-pods",namespace="minecraft"}` mapped
  `1` Up / `0` Down; status response time
  `1000 * minecraft_status_response_time_seconds{job="kubernetes-pods",namespace="minecraft"}`;
  TPS (ticks per second; 20 is normal)
  `mc_tps{job="minecraft-tickscope", window="1m"}`; MSPT (milliseconds per tick;
  p95 is the slow-tick line 95 of 100 ticks stay under)
  `1000 * histogram_quantile(0.95, sum by (le, server) (rate(mc_tick_time_seconds_bucket{job="minecraft-tickscope"}[5m])))`;
  and container restarts
  `sum(kube_pod_container_status_restarts_total{namespace="minecraft"})`.
- **Tick health** — TPS by window
  `mc_tps{job="minecraft-tickscope"}` by `window`, with threshold lines at 18
  and 19; and MSPT p95/p99 from the same
  `mc_tick_time_seconds_bucket` histogram at the `0.95` and `0.99` quantiles,
  with 50 ms and 100 ms lines. The histogram smooths a single slow tick over
  five minutes; the exact-percentile gauge `mc_tick_duration_seconds` stays
  documented in the chart README and is not charted. Both TPS and MSPT series
  stop while nobody is online because Paper pauses ticking, so a gap is idle,
  not a fault.
- **Server resources** — heap used and ceiling
  `mc_jvm_memory_used_bytes{job="minecraft-tickscope", area="heap"}` beside
  `mc_jvm_memory_max_bytes{job="minecraft-tickscope", area="heap"}`; GC pause
  share `100 * sum by (gc) (rate(mc_jvm_gc_seconds_total{job="minecraft-tickscope"}[5m]))`;
  and storage backing `/data`
  `100 * (1 - node_filesystem_avail_bytes{node="streaming",mountpoint="/mnt/ssd0"} / node_filesystem_size_bytes{node="streaming",mountpoint="/mnt/ssd0"})`.
  `local-path` claims publish no `kubelet_volume_stats_*` bytes (see
  [`metrics.md`](metrics.md#what-prometheus-throws-away-before-storing)), so the
  storage panel reads streaming's `/mnt/ssd0` filesystem where
  `minecraft-server-data` lives; the 20 GiB claim has no per-claim metric, and
  the rule alerts at 80 %.
- **Containers** — CPU
  `100 * sum by (container) (rate(container_cpu_usage_seconds_total{namespace="minecraft", container=~"minecraft-server|minecraft-server-monitor", job="kubernetes-nodes-cadvisor"}[5m]))`;
  and working-set memory
  `sum by (container) (container_memory_working_set_bytes{namespace="minecraft", container=~"minecraft-server|minecraft-server-monitor", job="kubernetes-nodes-cadvisor"})`
  beside the server container's 8 GiB limit
  `container_spec_memory_limit_bytes{namespace="minecraft", container="minecraft-server"}`.
  Restricting the container label keeps the one-shot `config-copy` and
  `plugin-bootstrap` containers out of the memory legend.

The board was rendered on 2026-12-17 at 1600 px and 390 px: all thirteen
panels painted from the live beta data and stack cleanly on a phone-width
screen (players 1, status Up, TPS 20.00, MSPT p95 4.8 ms before the
deliberate-stop test). The heap and GC panels are blank before the plugin's
first scrape and a new pod's series start empty.

## Changing things

- Dashboards: `POST /api/dashboards/db` with `{dashboard, folderUid: "homelab",
  overwrite: true}`. Read one with `GET /api/dashboards/uid/<uid>`.

Dashboards are changed through that API and nowhere else: how to authenticate is in
[observability-conventions.md](../observability-conventions.md), and the ban on hand edits and
`kubectl` is at the end of [alerts.md](alerts.md#changing-things).
