# What watches the cluster, and what it misses

> **In one line.** Prometheus keeps the numbers, Loki keeps the logs, Fluent Bit ships them, and Grafana
> draws both and decides to alert; the gaps matter as much as the components.
>
> **Use it when** you want to know whether a fault would be noticed, or where an alert came from ·
> **Verified** 2026-12-15 · **Kind:** explanation
>
> **Sources** `cluster/helm/monitoring/`, `docs/reference/alerts.md`, the Grafana API

## What watches what

| Component | Job | Where | Keeps data for |
|---|---|---|---|
| Prometheus | collects metrics by scraping | `nas` | 90 days, 20 GiB cap |
| Loki | stores the logs | `nas` | 30 days |
| Fluent Bit | reads container logs on every node | DaemonSet, all nodes | nothing |
| Grafana | dashboards and alert rules | `nas` | its own database; one row of the nightly `nodes-nas` backup |

All four are wrapper charts under `cluster/helm/monitoring/`; the design is
[`2026-11-12-observability-stack-design.md`](../superpowers/specs/2026-11-12-observability-stack-design.md).
The three stateful ones use `local-path` claims, so the cluster's memory sits on `nas`: losing that disk
takes Grafana's dashboards and rules until the nightly backup is restored, and stops the watching until
the disk is back. Prometheus and Loki are rebuilt by their sources, which is why only Grafana has a
backup row ([Backups](backups.md)).

```mermaid
flowchart LR
  exp["exporters and node metrics"] --> prom["Prometheus, nas"]
  ctr["container logs"] --> fb["Fluent Bit, every node"] --> loki["Loki, nas"]
  prom --> graf["Grafana: dashboards, rules"]
  loki --> graf
  graf --> discord["Discord"]
  graf --> relay["alert relay"] --> board["board: alerts"]
```

## How metrics arrive

An exporter (a process publishing one service's numbers) is found by a `prometheus.io/scrape`
annotation on its pod, never a ServiceMonitor: there is no Prometheus Operator and its CRDs are not
installed. A new exporter needs the annotation, not a chart change; the interval is a minute.

The trap is size. K3s runs the control plane in one process, so each control-plane node republishes the
apiserver, etcd and scheduler *families* (one metric name and its label variants) three times over. Two
scrape jobs trim them back, `kubernetes-nodes` dropping the republished families and
`kubernetes-api-servers` the histogram buckets; without both trims Prometheus would need ~196k *series*
(one number over time per label set) and die at its 2 GiB limit.

Query recipes: [observability-conventions.md](../observability-conventions.md); exporter quirks and
measured series and targets: [reference/metrics.md](../reference/metrics.md#exporter-quirks).

## How logs arrive

Fluent Bit tails `/var/log/containers/*.log` on every node for container output, and since
2026-11-25 it also reads each node's own systemd journal — sshd authentication failures and the
kernel's `ufw` block lines — from the DaemonSet on that node. The line Loki stores is the
application's own message: Fluent Bit strips its own envelope (the pod labels, ids and CRI fields it
used to attach) before the write, because those are already stream labels or metadata. Container
lines carry `job`, `namespace`, `container` and `node`, with the pod name as metadata because it
changes on every restart; journal lines carry `job`, `source="journal"` and `unit` (`ssh` or
`kernel`), and the node is `_HOSTNAME` inside the line. What a line looks like now, and what it cost
before: [reference/metrics.md](../reference/metrics.md#exporter-quirks).

## What you look at

Dashboards live in Grafana's database, not in git, one question each:

| Dashboard | Question |
|---|---|
| Health | what is down, crashing or firing now? |
| Applications | why is this one namespace unhealthy? |
| Platform | nodes, control plane, Prometheus, when it is not an app |
| Logs | what is logged, and what is failing |
| Disks | drive health, life left, temperature, wear |
| Media | queues, downloads, Plex sessions |
| Network | switches: what is plugged in, and are the optics healthy |
| Cloud | is the internet-facing side healthy? |
| Backups | is each stream advancing, and did the night's jobs succeed? |
| Traefik | is the router serving, and which routes fail or run slow? |
| Security | is the door closed, and is the detector still reading? |
| Showcase | a screen for a spare display |

Panels, query quirks, how to change one: [reference/dashboards.md](../reference/dashboards.md).

## Where alerts go

Grafana evaluates every rule itself, once a minute. Prometheus holds no rules and there is no
Alertmanager, so if Grafana cannot evaluate, nothing fires.

Discord is where a person notices: warnings repeat every 12 hours, criticals hourly. Criticals also
reach a relay that opens a card in the board's `alerts` project once the delivery's bearer token
checks out; a repeat or a resolve writes nothing, and it never closes a card — that is an
investigation's job. Setup is
[runbooks/alert-relay.md](../runbooks/alert-relay.md), rules and silences are
[reference/alerts.md](../reference/alerts.md).

A silence suppresses the notification only: the rule still evaluates, reports firing and shows on
Health.

## What it misses

- **`local-path` claims publish no per-claim bytes**, so the claim-full rule is NFS-only; the filesystem
  rules watch that disk coarser.
- **Backup freshness is a CronJob age, not a repository fact**: `BackupStreamStale` reads
  `kube_cronjob_status_last_successful_time`, and the verifier reads each repository's newest
  snapshot. The second copy has the same shape one provider further out: `BackupCopyStale` reads
  `backup-copy`'s last success, and nothing lists the Scaleway snapshots themselves. Neither proves a
  restored file, which is why the drill log matters
  ([Backups](backups.md), [`runbooks/restore.md`](../runbooks/restore.md)).
- **No vulnerability scanning**: nothing reports which flaws the running images carry.
- **The public names are probed, narrowly**: a blackbox prober on `nas` checks three HTTPS endpoints
  and 22 DNS records, and since 2026-12-10 four queries against the two edge resolvers
  ([runbooks/cloud-monitoring.md](../runbooks/cloud-monitoring.md)); mail delivery,
  spend history and zone-versus-git drift are not checked.
- **No GPU XID or ECC alert**; the NVIDIA exporter publishes temperature, utilisation and framebuffer
  only.
- **No metrics for the NFS provisioners**, and for the Pi-hole resolver only its exporter and the
  per-client query rate read from its database — the recursor, cache hit rate and forwarding latency
  are not published.
- **Coverage outside pods and restarts is thin**: replica checks cover the core namespaces and
  `media-stack`; elsewhere only pod rules fire. Recyclarr is no longer a CronJob; its staleness rule
  reads the server's own `recyclarr_sync_job_duration_seconds_count` since 2026-12-04, summed by
  namespace before `increase` so a rollout's counter reset does not read as a missed sync, and a
  missing series (a server that is down) is left to the pod rules.
- **Alerting is one point**: if Grafana, Prometheus or `nas` goes down, no message is sent; accepted.
- **Two accepted faults are silenced, not fixed**: [`streaming`
  overheating](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-13-streaming-overheating-deferred.md) and [`nuc0`
  throttling](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-13-nuc0-throttling-accepted.md).

The full list, its evidence and re-check commands: [known gaps](../reference/alerts.md#known-gaps).
What is broken right now is not a page either: the firing list on
[Homelab · Health](https://grafana.kub.internal/d/homelab-health) and ArgoCD's application list are the
answer, and [Every day](../running-it/every-day.md) is the sweep that reads them.
