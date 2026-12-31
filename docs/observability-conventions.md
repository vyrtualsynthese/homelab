# Observability conventions

> **In one line.** What watches this cluster, where each component runs and how big it is, how to
> query Prometheus, Loki and Grafana without cluster access, and how metrics get in.
>
> **Use it when** you want a number out of the stack, or you are adding an exporter · **Verified**
> 2026-12-15, with the Prometheus basic auth live · **Kind:** reference
>
> **Sources** `cluster/helm/monitoring/prometheus/values.yaml`,
> `cluster/helm/monitoring/loki/values.yaml`, `cluster/helm/monitoring/grafana/values.yaml`,
> `cluster/helm/monitoring/fluent-bit/values.yaml`, `cluster/helm/monitoring/blackbox-exporter/values.yaml`,
> `cluster/helm/monitoring/json-exporter/values.yaml`,
> `cluster/helm/renovate/values.yaml`, `cluster/helm/platform/traefik/values.yaml`,
> `ansible/roles/traefik_logs/tasks/main.yml`,
> `ansible/roles/traefik_logs/defaults/main.yml` (the 200 MB and seven copies),
> `docs/reference/metrics.md` and `docs/reference/alerts.md`. The live stack was read through
> Prometheus and Grafana on 2026-11-25 and again on 2026-12-10; the CrowdSec Web UI log replay was
> read on 2026-12-15.

The general practice — how to choose a threshold, lay out a screen, verify a panel — lives in the
`observability-and-alerting` skill the agent stack ships; this repository names it in
`.opencode/opencode.json`. This file only records what is true **here** and would be wrong
elsewhere.

Each fact carries its measurement date: the sizing below and the counts behind
[`reference/metrics.md`](reference/metrics.md) were taken on 2026-11-13 against the live cluster,
after the media chart repairs. Re-verify a measured number before trusting it in a new document.

## What runs where

| Component | Version | Placement |
|---|---|---|
| Prometheus | 3.16.0 | `nas`, 2 GiB limit |
| Grafana | 13.4.0 | `nas`, 768 MiB limit |
| Loki | 3.7.11 | `nas`, monolithic |
| Fluent Bit | 5.2.1 | DaemonSet, all 4 nodes |
| blackbox exporter | v0.29.1 | `nas`, 64 MiB limit |
| json-exporter | v0.7.0 | `nas`, 64 MiB limit |

Fluent Bit tails `/var/log/containers/*.log` on every node, plus `/var/log/traefik/access.log` on
`streaming`; both are files a container writes. Every host path it mounts is **read-only** —
`/var/log`, `/var/lib/docker/containers`, `/etc/machine-id` and `/run/log/journal` — because a tailer
only reads, and a writable `/var/log` would let a compromised tailer rewrite the lines CrowdSec bans
from. The upstream chart leaves `/var/log` writable, so the wrapper restates its mount list (card
#580). Since the security detection it also reads each node's
own systemd journal, selected to `sshd` and to kernel messages only — the host's other units stay out
and the two new streams are sized in [`reference/log-budget.md`](reference/log-budget.md). The claim
sizes and how long each keeps data are in
[`reference/metrics.md#storage-and-retention`](reference/metrics.md#storage-and-retention).

What the pipeline carries in a day — 533,803 lines and 117 MB on 2026-11-22 — and the selector that
reproduces every figure are in [`reference/log-budget.md`](reference/log-budget.md). Read it before
treating a log volume as a regression: the seven-day total is dominated by two bursts that are over.

All five are wrapper charts under `cluster/helm/monitoring/`, one ArgoCD
Application each; the design is
`docs/superpowers/specs/2026-11-12-observability-stack-design.md`.

### Resource sizing

**Measured 2026-11-19 over 7 days** (working set, per container):

| Workload | avg | p95 | peak | request | limit |
|---|---|---|---|---|---|
| Prometheus | 966 MiB | 1,102 MiB | 1,618 MiB | 1.25Gi | 2Gi |
| Grafana | 538 MiB | 545 MiB | 553 MiB | 576Mi | 768Mi |
| Loki | 144 MiB | 193 MiB | 437 MiB | 256Mi | 1Gi |
| Fluent Bit (per pod) | 28 MiB | 44 MiB | 58 MiB | 32Mi | 128Mi |
| config-reloader | 9 MiB | 9.6 MiB | 9.9 MiB | 16Mi | 32Mi |
| pihole-exporter | 17 MiB | 18 MiB | 22 MiB | 24Mi | 48Mi |

The Prometheus and Loki rows are the 2026-11-19 pass over the seven days the
TSDB then held; it retains 90 days now (`storage.tsdb.retention.time`), with 10
days on disk on 2026-11-22, so the next pass can use a month. Fluent Bit was
re-measured on 2026-12-11 over three days, because the journal inputs raised its
working set well past the 2026-11-12 15-hour sample it used to carry; that row's
numbers are the worst pod, `streaming`. config-reloader is still that 15-hour
sample. `pihole-exporter` was
measured on 2026-11-26, in the change that repaired its authentication, then
re-measured on 2026-12-11 when its peak reached 92 % of the 24Mi limit; the
other four exporters are still unexamined. Grafana and `pihole-exporter` were
re-measured on 2026-12-11, and their rows carry that date rather than the
2026-11-19 one.
Grafana's row is the current pod generation, re-measured on 2026-12-11; the
2026-11-19 pass had measured the eight generations the rollouts left behind.

Prometheus keeps its 2 GiB ceiling because it sizes its own GC from the cgroup
limit and was OOM-killed at 1 GiB; its request moved from 1 GiB to 1.25 GiB.
Seven days put the p95 at 1,102 MiB, but the worst day was 1,162 MiB and the
trend is upward, so 1.125 GiB would have sat a hair below the recent steady
state. Grafana's request moved from 256 MiB to 416 MiB on 2026-11-19 because every
generation since 2026-11-17 ran above its 391 MiB p95; on 2026-12-11 it moved
again to 576 MiB, because the current generation has run at 538 MiB average and
545 MiB p95 since, past the 416 MiB request. Its limit moved from 512 MiB to
768 MiB on 2026-11-13, when the rebuilt pod filled the old limit to 74 %, and
this app evaluates and delivers every alert in the cluster. Loki's 256 MiB
request stays: its p95 is 193 MiB over the week and 216 MiB over the last 24 h,
and the 437 MiB peak on 2026-11-18 is the compaction burst its 1 GiB limit
exists for. Loki's rules sidecar is disabled — it watched for
Prometheus-Operator rule ConfigMaps this cluster does not install, and held
78 MiB with no limit. There are no CPU limits, by house rule. The numbers are
low because the cluster produces little log and query traffic: a 30-day Loki
query or a compaction burst is the case the headroom exists for, so re-measure
before lowering Loki further.

Four exporters live beside them: `mktxp` and `pihole-exporter`
on `nuc0`, `prometheus-smartctl` as a DaemonSet (its pods on `nas`, `nuc0`,
`streaming`, `rbp2`), and `snapraid-exporter` on `nas` — a second node-exporter with every default
collector off, serving the two files written into `/var/lib/node-exporter/textfile`: the snapraid
runner's last finished sync and the Renovate token's expiry
([`reference/alerts.md`](reference/alerts.md#alerting)). `mktxp` reads the CRS326 and CRS309
switches; since 2026-11-18 it is scheduled by `nodeSelector` on `nuc0` rather than by the retired
`node-type` label. Its image stays on `latest`: the registry publishes no
semver or digest-friendly tags.

`pihole-exporter` reads the two edge Pis by name — `pihole-rbp0.kub.local` and `pihole-rbp1.kub.local`
— and verifies the leaf each one serves against the internal CA root, mounted into the pod and named
through `SSL_CERT_FILE`. The names come from Pi-hole's own `02-my-wildcard-dns.conf`; cluster DNS
forwards off the node, so the lookup is the same one the LAN gets.

The blackbox exporter joined the stack on 2026-11-20: one replica on `nas`, probing the
public names and both DNS zones
([`runbooks/cloud-monitoring.md`](runbooks/cloud-monitoring.md)). It is the only pod in this stack that
does not use cluster DNS — `dnsPolicy: None` with DNS4EU's unfiltered pair, `86.54.11.100` and
`86.54.11.200` —
because Pi-hole rewrites `ashudev.com` to the LAN address `192.168.1.46`, and a
probe resolving through it would test Traefik instead of the public zone and call a
broken name green.

### Why the shipper is never killed for its output

Fluent Bit's `[SERVICE] Health_Check On` registers `/api/v2/health`, and that endpoint reports
delivery: it answers 500 once the output error or retry counters pass five inside its 60-second
window. Neither probe
reads it, on purpose. A liveness probe that does turns a Loki outage into a restart of the one
component that has to stay up and retry; a readiness probe that does removes the pod from
`fluent-bit.monitoring.svc`, which is where Prometheus reads the retry counters. Upstream defaults
liveness to a GET on `/`; both probes here GET `/` too, so the kubelet only checks that the HTTP
server answers. Delivery is the rules' business: `FluentBitDroppingLogs` reads
`fluentbit_output_retries_failed_total`, and `ScrapeTargetDown` notices a shipper that has gone.

The 2026-12-10/11 failure is why this is written down. `rbp2`'s shipper restarted 103 times in seven
hours. `in_systemd_collect()` (`plugins/in_systemd/systemd.c` in 5.2.1) seeks the journal's **head**
when `sd_journal_next()` fails — a journal file rotated out from under the saved cursor does it — and
the cursor it then saves sits at the oldest record. Loki rejects a sample older than
`reject_old_samples_max_age` — the 168-hour default, untouched by the chart, which sets only the
30-day `retention_period` — so `rbp2` replayed months of journal on every start, got a `400`, and
the health endpoint returned `500`; the liveness probe killed the container, which resumed at the same
cursor and did it again. It was never an OOM kill: the peak was 52.1 MiB of the 64 MiB limit, the exit
was 255 with reason `Unknown`, `container_oom_events_total` stayed 0 and no `Killed process` line
reached the node's kernel stream. A pod replacement empties the pod's `emptyDir` and so clears the
position DB, but this pod was not replaced: it has been `1/1` since `rbp2` rebooted into 26.04.1 at
04:37Z on 2026-12-11, and why the stuck cursor stopped resolving at that boot is not established.
The restart trap is the probe's, and that is the part this configuration closes.

### Node-exporter restarts are node reboots, not crashes

`prometheus-node-exporter` runs as a DaemonSet, and its pod object survives a node reboot, so
`kube_pod_container_status_restarts_total` counts boots of the host. Measured 2026-12-15 over 18
days: `gfntf` (`nuc0`) 7 restarts, `k8jpl` (`streaming`) 19, `p2f4r` (`rbp2`) 6, `vkhz7` (`nas`)
7 — and every restart lands within seconds of a host boot, never in the middle of an uptime.
`streaming`'s 19 restarts match its 19 host boots since 1 December; `nuc0` shows fewer restarts
than boots because the short power cycles of 15 December did not all reach the kubelet.

The evidence is the same on every pod: the last state is `Unknown` with exit code 255 — kubelet
killing the container as the node goes down, as on the GPU pods in
[`runbooks/gpu-operator.md`](runbooks/gpu-operator.md#what-a-node-reboot-does-to-these-pods) — the
container log stops at its startup banner, `container_oom_events_total` is 0, and the working set
peaks at 35 MiB of the 64 MiB limit. Read the host first: `node_boot_time_seconds` jumps in the
same minute, and `journalctl --list-boots` on the node shows the new boot ID. The boots seen in
the 18 days to 2026-12-15 were `streaming`'s bank-5 machine-check resets
([`runbooks/host-machine-check.md`](runbooks/host-machine-check.md)), the Ubuntu 26.04.1 release
upgrade on 10–12 December, and maintenance reboots driven by the operator.

## How to query the stack

Agents do not need cluster access for any of this. Prometheus, Grafana and Loki answer on their
hostnames; Prometheus wants a password since 2026-11-26, Grafana has its own sign-in, and Loki sits
behind the authentik gate since 2026-11-22, so the recipes below carry a credential instead of
reaching an open port.

**Prometheus** — `https://prometheus.kub.internal`, basic auth, and the password is the only thing
standing between a caller and every metric the cluster holds. It is Prometheus's own check
(`--web.config.file` in `cluster/helm/monitoring/prometheus/values.yaml`), not the route's
`lan-only` middleware, because that middleware admits the pod network as well as the LAN: a gate on
the route would leave `/api/v1/*` open to every pod. The name moved to TLS on card 850: the
credential is base64 in the header, so over plain HTTP it crossed the LAN readable to anyone
capturing traffic; the plain-HTTP router now only redirects. On WireGuard it is inside the tunnel
either way. Traefik terminates the TLS connection, so behind it the `Authorization` header reaches
the pod over the pod network in plain HTTP — as it does for every internal route — and this closes
the LAN capture path, not the pod-to-pod one. The recipe below passes
`--cacert ~/.config/secrets/kub-local/local-ca.pem` because the host is served by the cluster's
internal CA; `-k` would accept whatever answered and hand it the password.

The user is `ops`, and the password is `PROMETHEUS_AUTH_PASSWORD` in `~/.config/secrets/homelab.env`:

```bash
source ~/.config/secrets/homelab.env
curl -sG --cacert ~/.config/secrets/kub-local/local-ca.pem \
  -u "ops:$PROMETHEUS_AUTH_PASSWORD" https://prometheus.kub.internal/api/v1/query \
  --data-urlencode 'query=count(up==1)'
```

Two more users live in the same Secret and are not for a human: `grafana` is what the datasource in
`cluster/helm/monitoring/grafana` signs in with, and `reload` is what the config-reloader uses on
`/-/reload`, now behind the same check as every other path. The same `reload` user is what
Prometheus itself scrapes its own `/metrics` with (`scrapeConfigs.prometheus`, `localhost:9090`):
the web config authenticates that target like any other, so an unauthenticated self-scrape shows
as `up == 0` and fires `MonitoringDown`.

Useful endpoints: `/api/v1/query`, `/api/v1/query_range`, `/api/v1/targets`,
`/api/v1/rules`, `/api/v1/status/flags`, `/api/v1/status/config`.
It holds **no alert rules and no Alertmanager** (`alertmanager.enabled: false`,
`rule_files` empty): alerting lives entirely in Grafana.

**Loki** — `https://loki.kub.internal`, behind `kube-system-authentik-forwardauth` on the `websecure`
router, Admins only. Loki authenticates nobody itself (`auth_enabled: false`) and keeps 30 days of
every namespace's logs, so the gate is the only access control, and `/loki/api/v1/*` has no
exemption: the query API is exactly what it protects. The read door is gated; the one write door is a
separate router on `/loki/api/v1/push`, allow-listed to the two edge Pis' addresses, which is how their
backup diagnostics and their Pi-hole FTL rate-limit lines arrive — the latter from the 2026-12-09
change, once `hosts-pi.sh setup` runs on each Pi. The two are off-cluster and hold no identity. There
is no page to open on that host: `/ui/`
is Loki's operational API (`/ui/api/v1/cluster/nodes` answers JSON) and its frontend is a Grafana
plugin, so any other `/ui` path answers `307` to `/ui/404?path=…`. Logs are read in Grafana —
Explore, or Logs Drilldown at `https://grafana.kub.internal/a/grafana-lokiexplore-app/explore`, which
is where the authentik `Loki` tile points.

Queries from a script go through Grafana's datasource proxy, which holds the Loki datasource and
authenticates as Grafana does. `GRAFANA_TOKEN` is a Grafana service-account token in
`~/.config/secrets/homelab.env`. Every call below passes
`--cacert ~/.config/secrets/kub-local/local-ca.pem`, because `grafana.kub.internal` is served by the
cluster's internal CA; `-k` would accept whatever answered and hand it the token. The uid
`P8E80F9AEF21F6940` is the Loki datasource's, and every path from
[`reference/log-budget.md`](reference/log-budget.md) appends to it.

```bash
curl -sG --cacert ~/.config/secrets/kub-local/local-ca.pem \
  -H "Authorization: Bearer $GRAFANA_TOKEN" \
  "https://grafana.kub.internal/api/datasources/proxy/uid/P8E80F9AEF21F6940/loki/api/v1/query" \
  --data-urlencode 'query={job="fluent-bit"} | detected_level="error"'
```

The line is the application's own message, not a Fluent Bit envelope: the output strips the envelope
before it is stored (see the exporter notes in
[`reference/metrics.md`](reference/metrics.md#exporter-quirks)), so a query reads
`{job="fluent-bit"} | detected_level="error"` with no parser in between.

**Grafana** — `https://grafana.kub.internal`, served over the cluster's internal
certificate (`*.kub.internal`, with `*.kub.local` beside it in the SAN until the soak ends, from the
ashulab internal CA, [`runbooks/internal-ca.md`](runbooks/internal-ca.md)); the plain-HTTP router only
redirects, so scripts must use `https` and a client without the root installed
shows a certificate warning. `server.root_url` is set to that host in the wrapper
chart, because Grafana builds the Source and Silence links of every Discord alert
from it; leaving it unset produced `http://localhost:3000/`. The OAuth redirect
URI in the authentik blueprint carries the same scheme, so the sign-in flow does
not disagree with it. The API needs a bearer token from `$GRAFANA_TOKEN`,
exported by `~/.config/secrets/homelab.env`:

```bash
source ~/.config/secrets/homelab.env
curl -s -H "Authorization: Bearer $GRAFANA_TOKEN" \
  https://grafana.kub.internal/api/search?type=dash-db
```

The token belongs to a service account with the Admin role; the only interactive
user is `admin`. The dashboards, the rules, the contact points and the silences are
Grafana's own data: where they live, and what that costs, is in
[`reference/dashboards.md`](reference/dashboards.md) and
[`reference/alerts.md#known-gaps`](reference/alerts.md#known-gaps).

### Rendering a board

The Grafana image renderer is not installed, so the MCP's `get_panel_image` and the `/render`
endpoint answer `500`. The boards are rendered with Playwright against the real UI instead:

```bash
source ~/.config/secrets/homelab.env
npx --yes playwright@1.65.2 install chromium   # once, if the browser is missing
node hack/render-dashboards.mjs                # all fifteen, into out/wip/dashboard-renders
node hack/render-dashboards.mjs homelab-health # one board
```

[`hack/render-dashboards.mjs`](../hack/render-dashboards.mjs) sends `GRAFANA_TOKEN` as an
`Authorization` header, so no browser sign-in is needed. `PW_CHROME` names a specific Chromium
binary; `OUT_DIR` moves the output. The fifteen dashboards all live in the `Homelab` folder, which is
what lets the MCP service account read them.

## How metrics get in

- Scraping is **annotation-based only** (`prometheus.io/scrape`), except the
  documented `minecraft-tickscope` job below. There is no Prometheus Operator, no
  `ServiceMonitor`, and the CRDs are not installed. A new exporter needs the
  annotation, not a chart change.
- **Minecraft has a second pod exporter on its own job since 2026-12-17.** The pod's
  `prometheus.io/*` annotations can name only mc-monitor on `8080`, so the Paper TickScope
  plugin on `9101` (`mc_tps`, `mc_tick_duration_seconds`, `mc_tick_time_seconds_bucket` and
  JVM metrics; card #1698) is scraped by the dedicated `minecraft-tickscope` job. It selects
  namespace `minecraft` and label `app.kubernetes.io/name=minecraft-server`, rewrites the pod
  IP to `:9101`, and maps pod labels, `namespace`, `pod` and `node` like `kubernetes-pods`.
  The endpoint has no Service or Ingress; `allow-minecraft-server` admits only the Prometheus
  server pod on `9101`. Per-world and entity-type scans are disabled in
  `cluster/helm/minecraft/minecraft-server/config/plugins/TickScope/config.yml`; the metric
  names and labels are in that chart's README.
- Global scrape interval is **1 minute** (a few jobs use 5 m). Since 2026-11-18 the media
  stack's exporters are on the 5-minute jobs: they carry `prometheus.io/scrape_slow` in
  addition to `prometheus.io/scrape`, which is how the two `-slow` jobs are found and how
  the fast job refuses them. Their numbers — queue depth, library counts — move in hours.
- **K3s runs the whole control plane in one process.** Each control-plane node's
  kubelet endpoint republishes apiserver, etcd, scheduler and workqueue metrics,
  three times over. The `kubernetes-nodes` job drops those families and keeps
  kubelet/volume/storage; `kubernetes-api-servers` keeps the counters and sums and
  drops every histogram bucket. Without both trims Prometheus needs ~196k series
  and OOMs at 2 GiB.
- **Five more drop rules follow the same principle**: nothing is kept that no panel
  and no rule reads. The list, with the series each one removes, is in
  [`reference/metrics.md#what-prometheus-throws-away-before-storing`](reference/metrics.md#what-prometheus-throws-away-before-storing).
  A family with no reader is dropped at the scrape rather than dropped from a
  dashboard later: the write is what costs.
- **The two edge Pis are static jobs**, not discovery: `rbp0` 192.168.1.22 and
  `rbp1` 192.168.1.38, ports 9100 (node-exporter), 9902 (smartctl), 9323
  (Docker). They carry no `node` label, only `instance`, so dashboards label
  them by IP or map the IP to a name.
- **Loki and Grafana are static jobs too**, `loki.monitoring.svc:3100` and
  `grafana.monitoring.svc:80`, added on 2026-11-18. They publish the stack's
  own health (`loki_*` push failures, `grafana_*` rule-evaluation failures),
  which nothing scraped before. Scrape the **Service** port: Grafana listens on
  3000 in the container but its Service exposes only 80, so `:3000` times out.
- **The cloud probes are two static jobs too**, `blackbox-http` every minute against 3 endpoints and
  `blackbox-dns` every five minutes against 22 — 8 `ashudev.com` checks on its 2 authoritative
  servers, 3 `ashuvidz.com` checks on its 2. A multi-target exporter cannot be found by pod
  annotation — Prometheus has to rewrite each target's address into `__param_target` and name the
  module — so the targets are static, while the prober's own pod carries `prometheus.io/scrape` like
  any exporter. What that means for the `Cloud*` rules when the prober dies is in
  [`runbooks/cloud-monitoring.md` §8](runbooks/cloud-monitoring.md#8-known-limits).
- **The edge resolvers are probed directly** since 2026-12-10: `blackbox-pihole` asks each Pi's own
  `192.168.1.22:53` / `192.168.1.38:53` every minute, with `host` set to `rbp0` or `rbp1`. It exists
  because `pihole-exporter` keeps its last values when a fetch fails, so a Pi that answered once and
  then stopped is present in Prometheus with frozen numbers rather than absent — the probe is the
  only series that moves when the resolver dies. Each Pi is asked two questions (card #1507):
  `check: "public"` asks `example.com` and proves the Unbound recursor works, `check: "lan"` asks
  `grafana.kub.internal`, answered from Pi-hole's own `02-my-wildcard-dns.conf`, and proves its
  local answers are still served. The recursor has no scrape target of its own: Unbound publishes no
  Prometheus metrics, and the probe already measures the failure a client sees. The two rules are
  `PiholeDnsDown` and `PiholeExporterFailing` ([`reference/alerts.md`](reference/alerts.md)).
- **mktxp is annotation discovery**, like the in-cluster exporters: one pod with
  `prometheus.io/scrape` on port 49090, and 838 series for the two switches on
  2026-11-18. An unreachable switch publishes nothing rather than `up == 0`.
- **`snapraid-exporter` is annotation discovery too**, and the only exporter here whose number is
  written rather than measured: the runner on `nas` writes the marker file, the pod reads the
  directory, and the textfile collector is the only collector it enables. It publishes a handful of
  series — the timestamp, `node_textfile_mtime_seconds` and
  `node_scrape_collector_success{collector="textfile"}` — and **none of the host's own metrics**
  (`node_cpu_*`, `node_memory_*`, `node_filesystem_*`), because the defaults are off; the two
  `node_*` names it does publish are the textfile collector's own.
  `node_scrape_collector_success` answering `0` means the file was rejected, not
  that the sync is healthy.
- **The edge Pi-hole FTL log is a stream, not a metric.** The 2026-12-09 change adds a Fluent Bit
  service on each Pi that tails `/var/log/pihole/FTL.log`, keeps only the `Rate-limiting <ip> for at
  least <n> seconds` and `Ending rate-limitation` lines, and pushes them to the Loki write door under
  `{job="pihole-ftl", host="rbp0"|"rbp1"}`. It starts with `hosts-pi.sh setup`. This is the one
  Pi-hole signal Prometheus does not hold: the exporter's summary has no per-client rate-limit state.
  The rules are `PiholeRateLimitSustained` and `PiholeRateLimitRepeated`
  ([`reference/alerts.md`](reference/alerts.md)).
- **The edge Pi-hole per-client rate is a textfile metric, not a scrape.** Since 2026-12-11
  `pihole-client-rate.timer` runs `/usr/local/sbin/hosts-pi.sh rate` every minute; it counts FTL's
  long-term `queries` view per client over the fully-flushed minute `[now-120, now-60)` and rewrites
  `/var/lib/node-exporter/textfile/pihole_client_rate.prom`. The Pi's own node-exporter serves it and
  the existing static `rbp0`/`rbp1` jobs scrape it, so there is no new target. The figure is
  `pihole_client_queries_per_minute{client}`; `pihole-exporter`'s `pihole_top_sources` is a 24-hour
  rolling count, not a rate, which is why the database is read. The one-to-two-minute lag is FTL's
  flush interval (`database.DBinterval`, 60 s), not a scrape delay.
- **The security exporter carries the CrowdSec detail without an unbounded label.** Its `security-exporter` process reads the LAPI's local alerts (last 24 h) and active local decisions with the same watcher machine that reads the CAPI guard, and publishes only bounded aggregates to Prometheus:
  `homelab_crowdsec_local_decisions_active{scenario,origin,country}` and
  `homelab_crowdsec_local_alerts_24h{country}`, plus the always-present
  `..._total` gauges so a quiet day reads 0 rather than looking unread. The address and the city are not labels; each alert and
  each active decision is printed once as a JSON line, which Fluent Bit ships to the gated Loki store
  (`{namespace="security", container="exporter"}`), where the Security dashboard reads top
  cities and the recent table. Loki retains those lines for 30 days and only authentik `Admins` can
  read them; the addresses also remain in the LAPI's database and the router/authentik logs. The city
  name is looked up in the official `GeoLite2-City.mmdb` that
  the pinned `crowdsecurity/crowdsec` image ships: an init container copies that one file into the
  exporter's emptyDir, the pure-Python `maxminddb` reader is vendored under
  `cluster/helm/security/security-exporter/files/maxminddb/` (Apache-2.0), and a missing file logs once
  and reads `unknown`. No new egress was added. The two new families are bounded: on 2026-12-15 the
  live LAPI held 18 scenario/origin/country combinations and 14 countries (including `unknown`).
  Both alert reads request 1,001 rows and past 1,000 keep the previous detail snapshot rather than
  undercount a spray or blind the posture and CAPI gauges; a pod restart re-emits the 24-hour
  alerts, which can double a Loki count until the old lines age out of the 24 h window.
- **LiteLLM's Prometheus callback is annotation discovery on the slow pod job.** Its `/metrics` on
  port 4000 carries `prometheus.io/scrape` and `prometheus.io/scrape_slow`, so it is scraped every
  5 minutes by `kubernetes-pods-slow`; the LAN route negates `/metrics`, and the network policy admits
  only Prometheus on 4000. On 2026-12-16 the target exposed 1,080 series across 77 families (5,544
  stored across all pod generations in 24 h). Its own `prometheus_exclude_labels` and
  `prometheus_exclude_metrics` in `cluster/helm/llm/litellm/files/config.yaml` keep 12 families and
  drop 19 unread labels; the `kubernetes-pods-slow` job drops the remaining `_created` metadata and
  three gauges the exclusion list cannot name. The kept families and why are in
  [`reference/metrics.md`](reference/metrics.md#exporter-quirks).
- **LLM provider quota and credit come from `json-exporter`, static-scraped since 2026-12-31.**
  One replica on `nas` runs `quay.io/prometheuscommunity/json-exporter:v0.7.0` and turns three
  provider API responses into gauges, plus GitHub Actions billing: `opencode-go-quota` and
  `commandcode-credits` every 15 minutes, `deepseek-balance` and `github-actions-quota` every hour,
  each a `scrapeConfigs` job pointing at `json-exporter.monitoring.svc:7979/probe?module=…&target=…`.
  The module config has no environment expansion; each module reads its bearer token from a file
  under `/srv/secrets/`, mounted from the hand-made Secret `json-exporter-keys` in `monitoring` (the
  values are copied from the `litellm` Secret because Secrets do not cross namespaces); the GitHub
  module reads the optional `github-billing` Secret at `/srv/github/token`. The metrics and their quirks are in
  [`reference/metrics.md`](reference/metrics.md#exporter-quirks); the dashboard is
  [`Homelab · Quota and credits`](reference/dashboards.md); the rules are `LLMQuotaNearLimit`,
  `LLMCreditsLow`, `LLMQuotaEndpointDown`, `LLMQuotaDataStale` and `GitHubActionsQuotaNearLimit` in
  [`reference/alerts.md`](reference/alerts.md#alerting).
- **Argo CD's three components are annotation discovery since 2026-11-22**, on their **metrics
  Services** — controller 8082, repo-server 8084, server 8083 — not on the pods.
  `global.addPrometheusAnnotations` stamps the annotation; `controller.metrics` and
  `repoServer.metrics` are what make the first two Services exist. The Services are headless, so an
  endpoint is the pod's own address and the scrape is a pod-to-pod connection: **the chart's own
  policy allows the named `metrics` port to any namespace through an empty `namespaceSelector` peer,
  and this k3s does not enforce that peer** (measured 2026-11-22: with the chart's rule the only one
  on the controller, 8082 refused a pod in `monitoring`; the same pod was allowed by a rule whose
  peer was an `ipBlock`, with the named port or the numeric one). `cluster/helm/argocd/values.yaml`
  carries that numeric `ipBlock` rule for 8082 and 8084 beside the chart's own. Read the matrix the
  way it was measured: the port form is not the variable, the peer form is.
- Prometheus is pinned to `nas`. Its memory limit is 2 GiB and the GC target
  follows the cgroup limit, so lowering it below the working set restarts the
  OOM loop of 2026-11-12.

**Measured on 2026-11-18**, after the drop rules landed (the 2026-11-13 figures in brackets):
**73,835 head series** (121,431), **1,151 samples/s** (1,980), 52 scrape targets. Series by
job: `kubernetes-api-servers` 22,160 (49,243), `kubernetes-service-endpoints` 19,574 (27,748),
`kubernetes-nodes-cadvisor` 11,628 (22,105), `kubernetes-pods` 6,413 (8,841), `kubernetes-nodes`
2,590 (7,207), `grafana` 2,283 (new), `rbp0` 1,343, `rbp1` 1,341, `loki` 979 (new), `prometheus` 895
(1,309). The working set did not follow the series count down: 1,195 MiB p95 in the half hour after
the change against 1,185 MiB over the 24 hours before it. The request was then still 1 GiB against a
working set above it — a sizing question, not a scrape one, answered on 2026-11-19 by raising it to
1.25 GiB ([the sizing table](#resource-sizing)); the detail is in
[`reference/metrics.md`](reference/metrics.md#what-prometheus-throws-away-before-storing).

**Re-measured on 2026-12-10:** **98,111 head series** and **1,289 samples/s** over **87 targets**,
with **6.50 GB** of TSDB blocks against the 25 GiB `prometheus-server` claim and 915 MiB of working
set. The 33 % series growth since 18 November follows the exporters added since — CrowdSec, Argo CD
and the edge Pi-hole streams — so the next drop-rule pass starts by asking which of those families no
panel and no rule reads. At the observed rate the 25 GiB claim projects to roughly 75–80 days, short of
the 90-day retention: re-check the block size before trusting the full window.

Argo CD joined the same job on 2026-11-22: its three components expose 3,384 series, the drop rule
keeps at most 350, and the first scrape after the restarted pods stored 189 — a process that has not
yet synced publishes fewer. The job holds 18,968 stored series that evening.

**Measured on 2026-11-18, after the media trim:** the media stack's ten targets
were 979 of `kubernetes-pods`' 6,429 live series and wrote 16.3 samples/s. They
now hold 248 series and write 1.6 samples/s, because 731 are dropped at the
scrape and eight of the ten targets moved to the 5-minute jobs
([`reference/metrics.md#exporter-quirks`](reference/metrics.md#exporter-quirks)).

## What the router logs

**The URL is not in the store, and the client is.** Since 2026-11-25 Traefik writes its access log
to `/var/log/traefik/access.log` on `streaming` — a file owned by `65532:65532`, mode `0660`, rotated
at 200 MB with seven copies — and Fluent Bit tails it. The file carries the path and the user agent
because CrowdSec's `crowdsecurity/traefik-logs` parser needs both to recognise probing;
[the security design](superpowers/specs/2026-11-25-security-detection-design.md) says why the
detector was worth that. Fluent Bit removes `RequestPath`, `request_User-Agent` and
`RequestReferer` before Loki, so what the 30-day store holds is:

| Field | In the store | Why |
|---|---|---|
| `ClientHost`, `ClientAddr` | yes | `ClientHost` is the source address and the field CrowdSec reads; `ClientAddr` is kept so the parser's destination field is not empty |
| `DownstreamStatus`, `RouterName`, `RequestHost`, `RequestMethod`, `Duration`, `TLSVersion` | yes | unchanged since the 2026-11-22 measurement, two paragraphs below |
| `RequestPath` | **no** | FileBrowser share tokens, Plex tokens; removed by Fluent Bit |
| every header except `User-Agent` | no | dropped by Traefik before the file is written |
| `User-Agent` | **no** | in the file for the detector, removed by Fluent Bit |
| `ClientUsername`, `ClientPort` | no | dropped by Traefik |

Two consequences worth knowing before writing a query: `{job="fluent-bit", container="traefik"}`
still resolves, because the file's output carries that label statically — but it also matches the
router's **own stdout**, which is logfmt and not JSON: measured on 2026-11-25, 28,883 stdout lines
against 3,148 access lines under that selector. A query about requests names `source="accesslog"`.
The second consequence: **a request the bouncer dropped has no line at all** — it never reaches
Traefik, so a banned address disappears from the log rather than appearing with a 403.

**Measured 2026-11-22** over the twelve minutes after that day's last restart (01:20–01:32Z): 153 lines
and 118 kB, so 769 bytes a line and **about 15 MB/day** at the night-time rate, against a pipeline that
carries 0.09 GB/day. An evening reads higher; the day's own figure is two queries away:

```bash
# bytes carried in the trailing 24 h — this is the day's volume
curl -sG --cacert ~/.config/secrets/kub-local/local-ca.pem \
  -H "Authorization: Bearer $GRAFANA_TOKEN" \
  "https://grafana.kub.internal/api/datasources/proxy/uid/P8E80F9AEF21F6940/loki/api/v1/query" \
  --data-urlencode 'query=sum(bytes_over_time({job="fluent-bit", source="accesslog"}[24h]))'
# lines in the same window; divide the two for the line size
curl -sG --cacert ~/.config/secrets/kub-local/local-ca.pem \
  -H "Authorization: Bearer $GRAFANA_TOKEN" \
  "https://grafana.kub.internal/api/datasources/proxy/uid/P8E80F9AEF21F6940/loki/api/v1/query" \
  --data-urlencode 'query=sum(count_over_time({job="fluent-bit", source="accesslog"}[24h]))'
```

Two panels on **Homelab · Traefik**, row *Request record*, read it: *Failed requests (4xx/5xx)* and
*Requests slower than 1 s, by router*. A long Plex stream belongs in the second one. Lines reach Loki
a few seconds late, because Fluent Bit batches on its own flush interval; Traefik's writer does not
wait.

The store itself is gated since 2026-11-22 (`authentik-forwardauth`, Admins only), so a line is no
longer readable by every device on the LAN — but it is still 30 days of every application's output,
not only Traefik's.

## Where the detail lives

| Question | Page |
|---|---|
| What does an exporter really publish, how long is data kept, what did the stack look like on 2026-11-13? | [`reference/metrics.md`](reference/metrics.md) |
| Which dashboard do I open, and how do I change one? | [`reference/dashboards.md`](reference/dashboards.md) |
| What do the rules check, why is this silenced, and what is not monitored? | [`reference/alerts.md`](reference/alerts.md) |
