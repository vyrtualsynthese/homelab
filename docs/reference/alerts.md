# Alerts: the rules, the silences and the gaps

> **In one line.** Every alert rule in Grafana's two `homelab-core` groups, what each one protects,
> why the three remaining silences exist, the pattern a rule must follow to fire at all, and the holes
> nobody watches.
>
> **Use it when** an alert fired and you want to know what it means, you are writing or editing a
> rule, or you are asking whether something is monitored at all · **Verified** 2026-12-15 · **Kind:** reference
>
> **Sources** the live rules and the two contact points, read from Grafana's API on 2026-11-26,
> 2026-11-27, 2026-11-28, 2026-11-29, 2026-12-05, 2026-12-08, 2026-12-09, 2026-12-10, 2026-12-11,
> 2026-12-12, 2026-12-14 and 2026-12-15 ·
> `cluster/helm/monitoring/grafana/values.yaml`, `cluster/helm/renovate/`,
> `docs/observability-conventions.md`, and the two
> exports under `cluster/helm/monitoring/grafana/export/{traefik,security}/rules.json`

The overview — what runs where, its sizing, and how to query the stack:
[`observability-conventions.md`](../observability-conventions.md).

## Alerting

Grafana unified alerting, folder `Homelab`, **two rule groups split by cadence
on 2026-11-18**: `homelab-core-fast` at **60 s** (41 rules) and `homelab-core` at
**300 s** (57 rules). **98 rules**, **two contact points**, and four child routes: two by severity and
two on `board=card` — one to each contact point.

The split rule is the `for` duration: a rule sits in the fast group when its `for`
is 5 minutes or less, or when it reports that something is down and its `for` is
longer — `CoreDeploymentDown`, `CoreStatefulSetDown`, `CoreDaemonSetDown`,
`MediaDeploymentDown`, `DeploymentDown`, `CloudDnsCheckFailing` at ten minutes (since 2026-11-20),
`MergerfsBranchMissing` at ten (since 2026-12-10),
and `ScrapeTargetDown` at fifteen because its whole job is noticing that data
stopped arriving. Two rules with `for: 0s` stay in the slow group on purpose, because
their input is an event rather than a state: `DocsSiteRemovalBurst` counts a line
the docs builder prints at most once a run, and `GrafanaRelayDeliveryFailing` reads
a counter that only moves when a delivery fails, so five times the checks buys
nothing. Everything else is
checked every five minutes: `CertificateExpiring`, `CloudTlsCertificateExpiring`,
`RestoreDrillOverdue` and `ArgoAppAutoSyncOff` (all `for: 1h`), the three disk-fill predictions (`for: 30m`), the temperature and
SLO-ish checks (`for: 10m` and above). The slowest ratio is the `for: 15m` LiteLLM rules in
`homelab-core`: a third of their own `for` between checks, so an alert is delayed by up to five
minutes and never by more than that. At 99 rules (read back 2027-01-01 in the live database,
`DeploymentDown`, `SecurityCapiLanBan`, the five LiteLLM rules, the four LLM quota rules, the GitHub
Actions quota rule and the five Minecraft rules included) the load is **52.4 evaluations a minute** — 41 rules every 60 s plus 57
every 300 s — just above
35.0 when the split was made, with
all 35 rules of that day on the fast cadence.

**Delivery**: contact point `discord-homelab` (type `discord`).
`group_by [alertname, instance]`, `group_wait 30s`, `group_interval 5m`.
Warnings repeat every **12 h**; a child route matching `severity="critical"`
repeats every **1 h**. A third child matches `board=card` and repeats every **8760 h** — Grafana
stores it as `1y`. A rule carrying that label is one a person wants told once: the notice lands in
Discord and as a card on the `alerts` board, and nothing follows while the condition holds. The
Discord webhook exists only in that contact point, and its URL is unreadable through the API — a
secure field, returned as `[REDACTED]`.

**The Discord message is a template this repository owns, not Grafana's default** (2026-11-27).
The default renders every label and every annotation of every alert in the group: one failed Job
became twenty lines, half of them kube-state-metrics labels. The contact point now carries a
five-line message — status with the rule's severity, the rule's own `summary`, its `description` in
italics, and a link to that rule — so a person reads what fired, on what, and what to do, without
opening Grafana to find out which of the eleven labels mattered. `summary` and `description` are
what the template reads, which is why a new rule without them sends a near-empty message. The link
comes from the alert's own `GeneratorURL`, not from the `__alert_rule_uid__` label: Grafana strips
reserved `__` labels from `.CommonLabels`, so the first version's lookup always fell through to
`/alerting/list` (measured on 2026-11-28 against the Traefik message). `GeneratorURL` already
carries `/alerting/grafana/<rule uid>/view`, which is the page a reader wants.

Grafana 13 removed the receivers config API that used to edit this (`410`, pointing at the app
platform), so the contact point is read and written through
`/apis/notifications.alerting.grafana.app/v1beta1/namespaces/default/receivers`: the resource is
named by an opaque id in its `metadata.name` (`5r3rf4ehww54ynn9f2iidip63` for `vikunja-alerts`,
measured 2026-12-10; the base64 title the first write used resolved on `v0alpha1` only and now answers
404), and its `secureFields` map — `{"url": true}` for Discord, `{"authorization_credentials": true}`
for the webhook's bearer token — is what preserves a masked field across a write, with the value
itself sent in `settings` and returned redacted on read. The write is therefore no longer forbidden to
automation, but a test send is what proves it did not drop a field:
`POST …/receivers/<name>/test` with `{"integration": {…}}` answers `{"status":"success"}` only when
the target accepted the post. The test is inline-only — it sends the integration in the body and never
patches in a stored secure field (measured 2026-12-10: a test carrying the stored `uid` but no
credential still got `401`), so a stored credential is proven by a real delivery, not by this call. A
new secure value is written by *replacing* the integration — omit `uid`, send the value in `settings`,
and Grafana stores it encrypted and assigns a new uid; marking a field in `secureFields` on an existing
uid means "keep the stored one", so it writes nothing when nothing was stored. That test is also the
only way to see the Discord template render, since the message itself cannot be read back.

**A failure that leaves no work item is a ticket, not a message** (2026-11-27; the Traefik rule
joined on 2026-11-28; `ArgoAppAutoSyncOff` on 2026-12-10; `RenovateTokenExpiring` on 2026-12-10;
`TraefikProviderNotDelivering` on 2026-12-11).
Fourteen rules carry `board: card`: `JobFailed`,
`BackupStreamStale`, `BackupJobAbsent`, `BackupCopyStale`, `PostgresDumpStale`, `PostgresDumpAbsent`,
`DriveWorn`, `EdgeBackupBroken`, `TraefikConfigReloadFailing`, `TraefikPluginDisabled`,
`TraefikProviderNotDelivering`, `ArgoAppAutoSyncOff`, `DocsSiteRemovalBurst` and `RenovateTokenExpiring`. The reasoning is the one class of failure whose silence is invisible:
nothing on a dashboard looks wrong when the nightly dump stops producing files, and a warning that
repeats every 12 h scrolls out of Discord by morning. The `postgres-dump` failure of 2026-11-27 is
the specimen — three refused pods at 02:30Z, one Discord message, and no work item anywhere, so
deciding to fix it was a conversation rather than a card waiting in `Backlog`. `JobFailed` carries
it for every Job, not only the dump, because a batch workload that exhausts its retries is a failure
somebody has to look at; `DriveWorn` keeps it from before, being the drive rule that asks rather than
pages; and a refused Traefik configuration keeps serving the last good one, so the card is where the
refusal waits for a person even though the router logs it. An Application with its sync switched off
belongs to the same class from the other side: it stays `Synced`, so every dashboard shows it healthy
while each merge to `develop` that changes it waits for someone to press Sync. The cost is the same for all fourteen: one
notice, `1y` between repeats, and one card per incident that the relay never closes — a warning that
recovers on its own still leaves its card for a person to move. For `JobFailed` that is one card for
*all* failing Jobs, not one each: the routes group on `[alertname, instance]` and `instance` is
kube-state-metrics' own address, so the card is titled after the first Job and its body counts the
others.

**The second contact point is what writes the card.** `vikunja-alerts` posts to `alert-relay` in
`monitoring`, presenting a bearer token held as a secure field; the relay refuses a delivery without
it, before the body is read. An authenticated delivery opens one card per incident on the `alerts`
board, writes nothing while that card sits in Backlog or Doing, opens a fresh card when the newest
one is in Validation or Done, and never moves or closes one
([`runbooks/alert-relay.md`](../runbooks/alert-relay.md)). Two child
routes reach it: `severity="critical"` every **6 h**, and `board=card` every **1 y**. The relay itself
has no severity filter — the routing tree decides, and the relay writes a card for whatever arrives
once the credential checks out.

**The lifecycle is enforced by a job, not remembered.** `alert-relay-lifecycle` runs every five
minutes in the same chart. It reads the `alerts` board and follows each alert card's `blocked` fix
cards — the relations a session writes when it opens the work: the alert moves to Doing while any fix
is open, and to Validation once every fix is in Validation or Done. Validation is terminal, nothing is
moved backwards or closed, and the job writes only the `alerts` board. It reads the repository boards
to learn each fix's column, so `bot-alertmanager` holds read-only on boards 2, 3, 5, 8 and 12, and
`bot-opencode` holds read+write on `alerts` to write the relations and the cause. A fix card it cannot
read fails that alert card loudly rather than closing it early.

**Rule set and live state on 2026-11-13 (the three `Cloud*` rows read back on
2026-11-20, the counts and `GpuNotAllocatable` on 2026-11-22,
`ArgoAppRenderFailing` added and proved on 2026-11-22, the two `Postgres*` rows
added on 2026-11-22, the `DriveWorn`/`DriveFailing` split and the `DiskTooHot` / `BackupStreamStale`
threshold corrections on 2026-11-25, the two Traefik rules retuned to a request
count and `CloudDnsCheckFailing` to a sustained failure on 2026-12-05,
`SnapraidParityStale`, which is created through Grafana's provisioning API after
its metric reached `develop`, `BackupCopyStale` and `ArgoAppAutoSyncOff` on 2026-12-10,
`MergerfsBranchMissing` on 2026-12-10, and `RenovateTokenExpiring` on 2026-12-10, also created after
its metric reached `develop`, and `QbittorrentFirewalled` on 2026-12-12 — the state below is the state
it was written with, confirmed by the first read-back):**

| Rule | Condition | for | Severity | State |
|---|---|---|---|---|
| `NodeDown` | `1 - up` for the six node exporters | 5m | critical | inactive |
| `NodeLinkDown` | the node's kernel journal records `Link is Down` for its NIC — the node cannot be scraped while its only uplink is down | 0s | critical | inactive |
| `KubeNodeNotReady` | node Ready condition false | 5m | critical | inactive |
| `CoreDeploymentDown` | 0 available replicas in kube-system/monitoring/argocd | 10m | critical | inactive |
| `CoreStatefulSetDown` | ready < desired in those namespaces | 10m | critical | inactive |
| `CoreDaemonSetDown` | available < desired in those namespaces | 10m | critical | inactive |
| `MediaDeploymentDown` | a `media-stack` Deployment at 0 available | 10m | warning | inactive |
| `DeploymentDown` | any other namespace's Deployment at 0 available, `minecraft` included since its chart runs `replicaCount: 1` (2026-12-17) | 10m | warning | inactive |
| `KubeStateMetricsDown` | `absent(up{service=...} == 1)` | 5m | critical | inactive |
| `NodeFilesystemReadOnly` | filesystem mounted read-only | 5m | critical | inactive |
| `MergerfsBranchMissing` | one of `nas`'s six `/mnt/hddN` branches has no filesystem, or the union is smaller than the sum of the branches — the media on it is invisible through `/mnt/storage` | 10m | critical | inactive |
| `MonitoringDown` | `1 - up{job="prometheus"}`; `execErrState: Alerting` | 5m | critical | inactive |
| `DriveWorn` (`bg5bcigrw9xxcb`) | rated life under 10 %, or smartctl exit bit 32 — the error log holds records, nothing is failing yet | 1h | warning | **firing** on `nas /dev/sdf` |
| `DriveFailing` (`eg5bcfrf3qs5cf`) | SMART failed, a pending or offline-uncorrectable sector, or exit bits 1–16 / 64 — the damage bits | 10m | critical | inactive |
| `ScrapeTargetDown` | any non-node target down, including the edge Pis' SMART and Docker exporters; Prometheus and kube-state-metrics excluded (own rules) | 15m | warning | inactive |
| `NodeCpuHigh` | >90 % by host | 15m | warning | inactive |
| `NodeMemoryHigh` | >90 % of `MemAvailable` | 15m | warning | inactive |
| `NodeTemperatureHigh` | hottest CPU or SoC sensor, selected by hwmon driver >80 °C | 10m | warning | **firing** on `streaming` |
| `GpuTemperatureHigh` | `DCGM_FI_DEV_GPU_TEMP` >80 °C | 10m | warning | inactive |
| `GpuNotAllocatable` | allocatable `nvidia.com/gpu` reads 0 on a node that registered the card | 10m | warning | inactive |
| `DiskTooHot` | drive >55 °C, or an NVMe >70 °C | 15m | warning | inactive |
| `DiskFillingUp` | filesystem >85 % | 30m | warning | inactive |
| `DiskWillFill` | predicted full in 24 h above 80 % used | 30m | warning | inactive |
| `PVCFillingUp` | claim >85 % (NFS claims only) | 30m | warning | inactive |
| `DiskReallocatingSectors` | any new sector in 1 h | 5m | warning | inactive |
| `RestartStorm` | 5+ restarts in an hour on a pod that still exists — the alert clears when the pod is replaced, instead of holding for the hour its dead series spends in the window (2026-12-12) | 5m | warning | inactive |
| `OOMKilled` | terminated by OOM in the last hour | 5m | warning | inactive |
| `JobFailed` | any Job with a failed pod, no success, and younger than 2 h | 5m | warning | inactive |
| `DocsSiteRemovalBurst` | the docs builder printed its `removal burst:` line — one run forgot more than one repository, 404s that are more likely a narrowed token than several deletions (Loki, `{namespace="docs", container="builder"}`) | 0s | warning, `board: card` | inactive |
| `ArgoAppRenderFailing` | an Application carrying a `ComparisonError` — Argo CD could not render it, so it no longer reports sync state | 10m | warning | inactive |
| `ArgoAppAutoSyncOff` | an Application whose `syncPolicy.automated` is switched off, so a merge to `develop` waits for a person while the Application stays `Synced` | 1h | warning, `board: card` | inactive |
| `RecyclarrNotSucceeding` | no successful recyclarr sync in 26 h, read from the server's own `recyclarr_sync_job_duration_seconds_count` (since 2026-12-04) | 5m | warning | inactive |
| `BackupStreamStale` | a backup CronJob other than the copy whose last success is older than its window — 26 h nightly, 8 days for the weekly `backup-prune` | 10m | warning | **firing** on `backup-nfs` |
| `BackupJobAbsent` | a backup CronJob with no `kube_cronjob_status_last_successful_time` series, so it is gone or has never succeeded | 5m | warning | inactive |
| `BackupCopyStale` (`cg6sto9nycwzke`) | the second copy's `backup-copy` CronJob has not succeeded in 26 h, or its series is gone — the Scaleway bucket then holds no new snapshots (`noDataState: Alerting`) | 10m | warning, `board: card` | inactive |
| `PostgresDumpStale` | the `databases/postgres-dump` CronJob's last success is more than 26 h old | 10m | warning | inactive |
| `PostgresDumpAbsent` | no `kube_cronjob_status_last_successful_time` series for `databases/postgres-dump`, so it is gone or has never succeeded | 5m | warning | inactive |
| `EdgeBackupBroken` | an edge Pi's nightly restic run exited non-zero, or its last success is more than 26 h old, read from the host's own `pi_backup_*` metrics | 15m | warning | inactive |
| `RestoreDrillOverdue` | newest restore-drill timestamp older than 90 days | 1h | warning | inactive |
| `SnapraidParityStale` | no completed snapraid sync on `nas` for 7 days, or no marker at all | 10m | warning | inactive |
| `FluentBitDroppingLogs` | output batches abandoned after retries, or records dropped from the logger queue | 10m | warning | inactive |
| `CertificateExpiring` | newest Traefik cert per SAN <21 days | 1h | warning | inactive |
| `TraefikRouterErrorRate` | 5xx share above 10 % per router, on a router handling at least 50 requests in 5 minutes (2026-12-05) | 10m | warning | inactive |
| `TraefikRouterLatencyHigh` | more than half a router's requests above 1 s, on a router handling at least 50 requests in 5 minutes; routers named `litellm-*` are excluded (2026-12-05, exclusion 2026-12-26) | 10m | warning | inactive |
| `TraefikConfigReloadFailing` | at least one Traefik configuration-error line in Loki over 15 min | 10m | warning, `board: card` | inactive |
| `TraefikPluginDisabled` | at least one `Plugins are disabled…` line in Loki in the last hour | 10m | warning, `board: card` | inactive |
| `TraefikProviderNotDelivering` | reload age above 30 min, with the canary successful in the last 30 min | 10m | warning, `board: card` | inactive |
| `LiteLLMGatewayErrorRate` | failed requests above 10 % of gateway requests over 20 min, with at least 2 failures and 10 requests | 15m | warning | inactive |
| `LiteLLMGatewayLatencyHigh` | p95 time to first token above 15 s over 20 min, with at least 5 requests | 15m | warning | inactive |
| `LiteLLMFallbackStorm` | successful fallbacks above 80 % of deployment attempts over 20 min, with at least 10 attempts | 15m | warning | inactive |
| `LiteLLMDeploymentUnavailable` | a lane with at least 2 failed deployment attempts and no successful response in 20 min | 15m | warning | inactive |
| `LiteLLMKeyBudgetLow` | a virtual key's remaining spend budget under 10 USD (dormant while the gauge reads `+Inf`) | 15m | warning | inactive |
| `LLMQuotaNearLimit` | OpenCode Go (rolling 5-hour, weekly, monthly) or CommandCode (rolling 5-hour, weekly) quota at or above 85 % used | 15m | warning | inactive |
| `LLMCreditsLow` | CommandCode prepaid credits (monthly + purchased + free) or DeepSeek USD balance under 5 | 15m | warning | inactive |
| `LLMQuotaEndpointDown` | a provider quota scrape job has `up == 0` (the provider or json-exporter failed) | 30m | warning | inactive |
| `LLMQuotaDataStale` | no new sample for an OpenCode Go or CommandCode series for over 1 h, or the DeepSeek balance for over 2 h (also fires when the series is absent) | 15m | warning | inactive |
| `GitHubActionsQuotaNearLimit` | GitHub Actions included minutes at or above 80 % used this month, or any paid minutes used | 15m | warning | inactive |
| `MinecraftTargetDown` | either Minecraft scrape target has `up == 0`, or both series are absent because the pod is gone | 2m | warning | inactive |
| `MinecraftRestarting` | the `minecraft-server` container restarted 3+ times in an hour while the pod still exists | 5m | warning | inactive |
| `MinecraftTpsLow` | `min_over_time(mc_tps{window="1m"}[5m]) < 18` while a player is online | 10m | warning | inactive |
| `MinecraftMsptHigh` | tick-duration histogram p95 above 50 ms over 5 minutes while a player is online | 10m | warning | inactive |
| `MinecraftDataFilling` | streaming's `/mnt/ssd0` filesystem, backing the local-path `/data` claim, above 80 % used | 30m | warning | inactive |
| `PodCrashLooping` | CrashLoopBackOff | 15m | warning | **firing, silenced** ×3 |
| `PodPending` | Pending, created <2 h ago | 15m | warning | **firing** on `databases/pgadmin-67c5f5c85` (missing Secret, 2026-11-14) |
| `PodNotStarting` | Scheduled, container still not started, older than 2 h | 5m | warning | inactive |
| `LokiSilent` | no Fluent Bit lines in 10 min (`noDataState: Alerting`) | 10m | warning | inactive |
| `SwitchDown` | `absent()` of the identity metric for either switch | 5m | critical | inactive |
| `SwitchSfpDegraded` | SFP+ receive loss or transmit fault | 10m | warning | inactive |
| `SwitchTemperatureHigh` | switch CPU >80 °C | 15m | warning | inactive |
| `SwitchLinkFlapping` | >5 link-down events in 1 h on a port | 10m | warning | inactive |
| `LokiWriteFailing` | sustained 5xx on the Loki push route | 10m | warning | inactive |
| `GrafanaAlertEvaluationFailing` | sustained rule-evaluation errors | 10m | warning | inactive |
| `GrafanaRelayDeliveryFailing` | Grafana's `webhook` delivery counter increased in 10 min, or the failure counter appeared within 10 min — a notification did not reach the relay | 0s | warning | inactive |
| `RenovateTokenExpiring` | `renovate_token_expiry_timestamp_seconds - time()` below 30 days — the fine-grained GitHub token behind Renovate is about to expire (`noDataState: Alerting`) | 1h | warning, `board: card` | inactive |
| `CloudEndpointDown` | `1 - probe_success{job="blackbox-http"}` — a public name answered something other than 200 | 5m | critical | inactive |
| `EdgeVpnAddressUnheld` | neither edge host reports `wg_vpn_vrrp_master 1`, so nothing holds `192.168.1.9` and clients have nowhere to dial (`noDataState: Alerting`) | 10m | critical | inactive |
| `EdgeVpnSnapshotStale` | `time() - wg_vpn_snapshot_timestamp_seconds > 600` on the authority, or the series absent — the copy stops advancing and a failover would serve an old peer set | 10m | warning | inactive |
| `EdgeVpnStandbyStale` | `time() - maximum(wg_vpn_sync_timestamp_seconds) > 900`, or the series absent on the standby — the pull has stopped; the timestamp only moves on a run that ended current | 10m | warning | inactive |
| `EdgeVpnSyncDiverged` | `wg_vpn_sync_diverged == 1` — the standby's copy was edited locally and the sync refuses to overwrite it, so the two disagree until somebody decides | 10m | warning | inactive |
| `EdgeVpnSplitBrain` | `sum(wg_vpn_vrrp_master)` above 1 for ten minutes — both Pis claim `192.168.1.9`, so the shared address has two claimants | 10m | critical | inactive |
| `CloudDnsCheckFailing` | `1 - max_over_time(probe_success{job="blackbox-dns"}[20m])` — every probe for one check failed across 20 minutes (2026-12-05) | 10m | critical | inactive |
| `CloudTlsCertificateExpiring` | days to the earliest public certificate, firing below 21 | 1h | warning | inactive |
| `SecurityBanBurst` | more than 20 new decisions created here in 10 minutes | 5m | warning | inactive |
| `AuthentikSignInFailures` | more than 20 failed authentik sign-ins in 15 minutes | 5m | warning | inactive |
| `AuthentikSignInSuccessAfterBurst` | a sign-in that worked, from a source with more than 20 failures in the same 15 minutes | 5m | critical | inactive |
| `HostSshBruteForce` | more than 10 failed SSH passwords on one host in 10 minutes | 5m | warning | inactive |
| `HostFirewallBlockBurst` | more than 200 `UFW BLOCK` lines on one host in 5 minutes | 5m | warning | inactive |
| `HostMachineCheck` | a kernel `mce: [Hardware Error]:` line on any host, in the last 15 min — both the 6.8 `Machine check events logged` and the 7.0 `CPU N: Machine Check` shapes since 2026-12-14 (2026-12-05) | 0s | critical | inactive |
| `SecurityExposureDrift` | an ungated route, or the public-host or privileged-controller count off its expected value | 10m | critical | inactive |
| `SecurityStackBlind` | the exporter stale or a family gone, the AppSec scrape gone, an agent pod not ready, or no access-log line in 10 minutes (`noDataState: Alerting`) | 5m | critical | inactive |
| `SecurityBouncerStalled` | the bouncer's decision-stream requests flat for 10 minutes | 5m | critical | inactive |
| `SecurityCapiLanBan` | a CAPI decision overlaps an entry in the `homelab-lan` allowlist, or the list is not 8 entries | 5m | critical | inactive |
| `SecurityHeartbeatStalled` | a machine's heartbeat older than 5 minutes (live pods only), or no CAPI pull for 2.5 h once the LAPI pod is that old | 5m | critical | inactive |
| `PiholeRateLimitSustained` | a client rate-limited by an edge Pi for at least 10 s in the last 5 min (Loki, `{job="pihole-ftl"}`) | 1m | warning | inactive |
| `PiholeRateLimitRepeated` | the same stream, at least three rate-limit lines for one client in 5 min | 1m | warning | inactive |
| `PiholeClientRateHigh` | a client averaging more than 5000 queries/min on one edge Pi — half the 10000 limit — from the Pi's FTL database through the node-exporter textfile (`pihole_client_queries_per_minute`, 2026-12-11, card #1450) | 2m | warning | inactive |
| `PiholeDnsDown` | `probe_success{job="blackbox-pihole"} == 0` — the edge Pi named by `host` stopped answering one of the two questions asked on its own `:53`: `example.com` A (the `public` check, which proves the recursor) or `grafana.kub.internal` A (the `lan` check, which proves its own local answers), named by `check` (2026-12-10, `lan` since card #1507) | 5m | critical | inactive |
| `PiholeExporterFailing` | more than five exporter warnings naming one edge Pi in 10 min — a rejected password, a refused connection or a TLS failure (Loki, `{job="fluent-bit", service_name="pihole-exporter"}`, 2026-12-10) | 5m | warning | inactive |
| `QbittorrentFirewalled` | `qbittorrent_transfer_connection_status{connection_status="firewalled"}` — the VPN provider's port forward is gone, so the client keeps downloading only from peers it dials out to | 30m | warning, `board: card` | inactive |

**`QbittorrentFirewalled`** (2026-12-12) is the check for the forward card 541 proved, and the only
thing that would notice it going away; why the forwarding is provider-side state is in
`cluster/helm/media-stack/qbittorrent/README.md`, section *Ports, one value*. The `for` is 30 minutes
for a measured reason: a restart reads `firewalled` until the first incoming peer arrives, nine
minutes on 2026-11-25, and a forward that is truly gone stays `firewalled` until someone re-registers
it. `noDataState: OK` because the expression returns an empty vector while connected — an exporter
that cannot answer is `ScrapeTargetDown`'s, since a dead or logged-out exporter answers `500` on
`/metrics`, which is what its `up` reads. It carries `board: card` because the fix is a person's: the
description names the port and the tunnel, and one card waits for whoever can re-register the
forward.

**`DocsSiteRemovalBurst`** (2026-12-10) is the one rule that watches a deletion rather than a failure.
The docs builder removes a repository's served tree when GitHub answers `404` for it, and a
fine-grained token answers the same `404` for a repository outside its selection, so a narrowed token
and a deletion cannot be told apart — one `404` is accepted as a deletion (card #711). What the rule
restores is the signal: the builder prints `# removal burst: <n> repositories forgotten in one run`
when a single run forgets more than one, which is the shape a scope change takes, and the rule matches
that line in Loki. It reads the builder's own words rather than counting `# forgot` lines, so the
threshold lives in one place, where the test exercises it. A single removal prints only its `# forgot`
line and is meant to pass quietly; a GitHub outage never reaches the probe at all, because the
repository listing fails first and the run returns without deleting anything (4–10 such lines a day,
all of them a dropped connection).

The **five edge VPN rules** (created 2026-11-27, restored 2026-12-10, the split-brain rule added the
same day) are one story in five pieces: two hosts answering for one address, a database copy that must
keep arriving, a refusal that must be seen when it fires, and the state where both hosts claim the
address. Each sits in `homelab-core` at `300 s` with `for: 10m`, and all five are
`noDataState: Alerting` — a stopped timer writes nothing, so absence is the failure, not a quiet
state. They are live: `wg_vpn_vrrp_master`, `wg_vpn_snapshot_timestamp_seconds`,
`wg_vpn_sync_timestamp_seconds` and `wg_vpn_sync_diverged` all answer from `rbp0` and `rbp1`. The
public forward is still per-Pi (51821→`rbp0`, 51822→`rbp1`; card #1197), so these rules watch the
shared `192.168.1.9` path and the pair's state, not the public endpoint.

**The shapes avoid the no-data trap.** A rule whose expression returns an empty vector while healthy
cannot use `noDataState: Alerting` — it would page on every healthy evaluation, the mistake
`RestoreDrillOverdue` avoids by putting its comparison in the threshold. These five therefore return a
sample in both states:

| Rule | Expression | Threshold |
|---|---|---|
| `EdgeVpnAddressUnheld` | `1 - sum(wg_vpn_vrrp_master)` | above 0 (critical) |
| `EdgeVpnSnapshotStale` | `(time() - wg_vpn_snapshot_timestamp_seconds) and on(job) (wg_vpn_vrrp_master == 1)` | above 600 s |
| `EdgeVpnStandbyStale` | `(time() - wg_vpn_sync_timestamp_seconds) * on(job) (wg_vpn_vrrp_master == bool 0)` | above 900 s |
| `EdgeVpnSyncDiverged` | `wg_vpn_sync_diverged` | above 0 |
| `EdgeVpnSplitBrain` | `sum(wg_vpn_vrrp_master) > bool 1` | above 0 (critical) |

The `and on(job)` on the snapshot rule selects the current authority, and the multiplication on the
standby rule yields `0` while that host holds the address, so a backup that has taken over is not
reported stale. The split-brain rule uses `> bool 1` for the same no-data reason: a bare comparison
would return `0` on a healthy pair and the threshold above 0 would stay quiet, while `bool` makes the
healthy case an explicit `0`. Its ten-minute gate is what separates a handover — two hosts at `1` in
adjacent scrapes — from a sustained two-holder state. The staleness rules subtract from `time()`
because the timestamp series never ages by itself: a script that stops leaves its last value standing,
which is what makes the subtraction work.

**`JobFailed`** is the batch-workload rule. Its expression is
`((kube_job_status_failed > 0) unless on(namespace, job_name) (kube_job_status_succeeded > 0)) and on(namespace, job_name) ((time() - kube_job_status_start_time) < 7200)`:
it fires for a Job whose pod failed and whose retry did not succeed, and it
resolves by itself after two hours even if the failed Job object stays in the
history. That window is what keeps one bad night from firing for days.

**`ArgoAppRenderFailing`** (2026-11-22) is the rule for an Application Argo CD cannot render at all.
Its expression is `argocd_app_condition{condition="ComparisonError"} > 0`: the gauge's value is the
count of conditions of that type, so the series exists only while the condition does, and the
threshold is simply "above 0". The message names the Application and its project, which is what the
alternative — the share of failed repo-server requests, the card's other suggestion — cannot do.

The reason this is not a rule on the log line is measured. Since card 643 the `found in Chart.yaml,
but missing in charts/` line is known to be routine: 789 of them in the 24 hours to 2026-11-22, each
one followed by a `helm dependency build` and a successful second render **inside the same request**.
That is why the repo-server recorded zero non-`OK` gRPC codes between its 04:00 start and the
measurement, and why a failed-request ratio would have been blind to the line while telling nobody
which Application broke. The condition is
the fault itself, and Argo CD sets it only when generation fails.

The metric is not free: the controller publishes no condition at all until
`controller.metrics.application.conditions` names the types to publish, which
`cluster/helm/argocd/values.yaml` now sets to `ComparisonError`. Its labels are `namespace`, `name`,
`project` and `condition`. The proof on the card: a throwaway Application pointing at a path that
does not exist went `pending` → `firing`, the summary named it, and deleting it cleared the rule;
`for: 10m` is what keeps a render that fails once and succeeds on the retry quiet.

**`ArgoAppAutoSyncOff`** (2026-12-10) is the other way an Application stops reading git: its
automation switch is off, so the merge is never applied. Its expression is
`argocd_app_info{autosync_enabled="false"} == 1`. The controller already exports the policy as a
label on the Application's own series, so the series exists only while the switch is off and the
threshold is "above 0"; nothing had to be added to the scrape. It is the rule that would have caught
the two gaps a person found on 2026-12-10 by hand: `network-policy-filebrowser` had carried only
`syncOptions: [Prune=true]` since 2026-11-26, and `network-policy-security` was created the same way
that day (#653 and #709). `for: 1h`, because the switch is turned off on purpose to debug a pod and
back on afterwards: a diagnostic window shorter than an hour should not write a card, and one longer
than that should. It carries `board: card`, since the Application stays `Synced` throughout and no
dashboard shows why the next merge did not apply. The proof: `/api/v1/eval` with the rule's own
`data` answers no instance while all 69 Applications are automated, and the same pipeline with the
expression narrowed to one live Application returns it and fires the threshold.

**`RecyclarrNotSucceeding`** covers the other half: a server that runs but never
finishes a sync leaves no failure to alert on. Recyclarr 9 has no CronJob, so
since 2026-12-04 the rule reads the server's own counter instead:

```
(increase(sum by (namespace, recyclarr_sync_job_status)
  (recyclarr_sync_job_duration_seconds_count{recyclarr_sync_job_status="succeeded"})[26h:5m])
  < bool 1)
* on (namespace, recyclarr_sync_job_status)
((time() - max by (namespace, recyclarr_sync_job_status)
  (recyclarr_sync_job_duration_seconds_created{recyclarr_sync_job_status="succeeded"}))
  > bool 93600)
```

and the condition is `> 0`, since the expression is now a 0/1 test rather than a
count.

`for: 5m`, and `NoData` is OK on purpose: a missing series means the server is
not being scraped, which the pod rules cover, not a silent sync failure. The
counter also carries `recyclarr_sync_job_trigger` (`manual` or `scheduled`); the
`sum by` drops it because a manual sync is a success too. The 26 h window is one
daily slot plus two hours of slack, the same margin the CronJob rule used.

**The counter is per pod, so the sum happens before the increase** (2026-12-08).
The Deployment uses `Recreate`, so a rollout starts a new pod with a new
`pod`/`instance` label and a counter that begins at zero. `increase` on the raw
counter is computed per series: the old pod's series is flat at its last value,
and the new pod's first sample is already `1`, so neither shows a step. The rule
therefore fired about 26 h after the last counted sync even though the daily sync
was succeeding. `sum by (namespace, recyclarr_sync_job_status)` collapses the pods
into one series first, so the new counter is read as a reset, which `increase`
counts. Detection keeps its full 26 h window across a rollout.

**The series' creation bounds it again** (2026-12-12). The aggregation alone is
not enough: it counts the reset only while the old pod's last sample is still
inside the 26 h window. Once that sample leaves the window — 26 h after the old
pod stopped — the only samples left are the new series, flat at its first value,
and `increase` returns 0: a false positive from then until the new pod's next
daily success, up to 22 h. Measured on 2026-12-11 at 23:20Z: the expression
dropped from 1.0032 to 0 exactly as the window passed the replaced pod's last
sample, while the last sync had succeeded 18 h earlier. The rule therefore also
requires `time() - max(recyclarr_sync_job_duration_seconds_created{…}) > 26 h`.
The `_created` of the `succeeded` series is the first successful job's start —
measured at 05:00:00Z for a pod that had started at 22:02Z the day before — so it
is a true lower bound on the last success and never suppresses one under 26 h
old.

The 2026-12-08 note that removed this guard said `_created` was the process start
and made a restarted pod unjudgeable for a day. The measurement above shows it is
the first success, so the guard suppresses only what cannot be true: a series
created by a success less than 26 h ago means a success less than 26 h ago. A pod
that never succeeds has no `succeeded` series at all, which is the `NoData` case
this rule already declares OK.

**It was a CronJob rule before that.** Until 2026-12-04 it fired when
`kube_cronjob_status_last_successful_time{namespace="media-stack",cronjob="recyclarr"}`
was more than 26 h old. It was scoped to recyclarr because KSM 2.20 no longer
publishes `kube_cronjob_spec_schedule`, so a generic rule cannot know how often
each CronJob should succeed.

**`BackupStreamStale`** (2026-11-20) is the same condition for the backup jobs, and it can be
generic because everything it watches lives in one namespace:
`(time() - kube_cronjob_status_last_successful_time{namespace="backup", cronjob!="backup-prune", cronjob!="backup-copy"}) > 93600`.
93600 s is 26 h, one daily slot plus two hours, and it covers the four nightlies — `backup-node-nas`,
`backup-node-nuc0`, `backup-node-streaming` and `backup-nfs` — plus `backup-verify`. The second copy
is excluded (`cronjob!="backup-copy"`) since 2026-12-10: `BackupCopyStale` owns it, and a fault
watched twice would arrive as two messages and two cards. The weekly
`backup-prune` cannot share that window: it runs on Sunday at noon, so for six days of every seven a
26-hour threshold is already true and the rule paged through the week on a job that was working. The
2026-11-25 correction gives it a second branch and its own window: 691200 s is 8 days, one weekly slot
plus one day, and the branch carries a `window` label so the summary says which one it measured
(`backup stream {{ $labels.cronjob }} has not succeeded in {{ $labels.window }}`). That keeps the
verifier under the nightly window with no rule of its own — a verifier whose last success is 26 hours
old is already firing this one — while the prune is still watched, just on the cadence it actually
runs. Its `for` is 10 minutes rather than 5, which is what keeps it in `homelab-core`: the split rule
puts a 5-minute `for` in the fast group, and a nightly job gains nothing from a 60 s evaluation. The
summary names `{{ $labels.cronjob }}` rather than a stream label because kube-state-metrics does not
publish CronJob labels on `kube_cronjob_status_last_successful_time`; `backup-node-nas` is the job,
`nodes-nas` is the stream, and the mapping is in the chart.

A stale backup and a *failing* backup are different faults, and only the second one reaches `JobFailed`
(the pod failed). A job whose pod starts and exits non-zero is both — `JobFailed` within its two-hour
window and this rule 26 h later — but a job that never runs at all, because the schedule stopped or
the sync removed it, only reaches this rule. That is the case worth having: a backup repository that
nobody writes to looks exactly like a healthy one until the day it is needed.

**`BackupJobAbsent`** (2026-11-22) covers the third shape of the same silence, and the one
`BackupStreamStale` cannot see. That rule compares the last-success timestamp against a window — 26
hours, or 8 days for the weekly `backup-prune`; when the CronJob is deleted, renamed, or has never
once succeeded, kube-state-metrics publishes no
`kube_cronjob_status_last_successful_time` series at all, and a threshold over a series that does not
exist stays green. One `absent()` term per job turns the missing series into a labelled alert: the
summary names the job, and a chart deleted altogether arrives as one notification carrying six
instances rather than six messages. It watches all six jobs — the four nightlies, `backup-verify`
and `backup-prune` — and is gated on kube-state-metrics answering —
`and on() (up{service="prometheus-kube-state-metrics"} == 1)` — because a dead kube-state-metrics
makes every term match at once, and `KubeStateMetricsDown` is the critical message for that morning.

`backup-prune` was the last term to arrive, on 2026-11-22. Its first scheduled run, that Sunday at
noon, failed: `restic` refused the `nfs` repository because the laptop read test earlier that day had
left a lock behind, so the job had never recorded a success. An `absent()` term added before that
first success would have fired on day one, which is the false page the delay existed to avoid. The
lock was cleared by hand, a manual run exited 0 on all four repositories, and the sixth term went in
the same evening.

**`BackupCopyStale`** (2026-12-10) watches the second copy, the four cluster repositories' mirror in
the Scaleway bucket, and it is deliberately shaped unlike the two rules above. Its one query is the
age of `backup-copy`'s last success — not a filtered comparison — so a healthy job answers a number
and an absent series is the failure itself: `noDataState: Alerting`, and a deleted CronJob, a renamed
one or one that has never succeeded all arrive the moment the series leaves. That is the gap the
`BackupStreamStale` row names (`noDataState: OK`, no `absent()`), and it costs this rule the quiet
state every other backup rule enjoys. `backup-copy` copies all four streams or fails, and a stream
without a mirror fails the job on purpose, so one series covers the whole copy; a per-stream age
would need a reader of the Scaleway repositories, and none exists. `KubeStateMetricsDown` is still
what explains a night this rule fires with nothing else wrong. Proved on the day it was written:
threshold lowered and `for` shortened under a silence, `Pending` then `Alerting` with
`cronjob="backup-copy"`, then reverted and resolved.

**`PostgresDumpStale` and `PostgresDumpAbsent`** (2026-11-22) close the same hole one namespace over,
around the job that produces the only backup of every database on the instance. Until that day the
two rules above watched namespace `backup` alone, so they saw the restic jobs and not
`databases/postgres-dump`; `JobFailed` only fires when a pod fails, and a CronJob that stops being
created has no pod at all. The failure that shape hides is slow and quiet: the claim directory stays,
so every row still resolves and every stream still succeeds, a little smaller each night, and the
14-day retention takes the last dump without anything saying so. The stale rule is the arithmetic of
`BackupStreamStale` against that one job — `(time() -
kube_cronjob_status_last_successful_time{namespace="databases",cronjob="postgres-dump"}) > 93600` —
and the absent rule is its `absent()` twin in the fast group. `backup-verify` carries the content
half: the `postgres-dumps` row declares `mustMatch: ["*.dump"]`, so the newest `nodes-nas` snapshot
must hold a dump under that claim, and a row that resolves to an empty directory fails the run naming
the row.

**`EdgeBackupBroken`** (2026-11-29) watches the same nightly question one machine further out, on the
two edge Pis. Those hosts run compose stacks, not cluster nodes: nothing schedules them, no kubelet
records whether a unit ran, and until this rule the only evidence of a stopped stream was
`backup-verify` failing at 08:30 the next morning with a snapshot-age message that named the stream,
not the host. The host now writes its own state: `ansible/pi/hosts-pi.sh monitor` installs
`pi-backup-state`, an `ExecStopPost` on `pi-backup.service` records the exit status of every run, and
a 15-minute timer records whether the timer itself is armed. The rule is
`(time() - pi_backup_last_success_timestamp_seconds) > 93600 or (pi_backup_last_exit_code != 0)` —
the verifier's 26-hour window against the host's own record, plus the case that fires on the night it
happens: a non-zero exit stays in the series until a run succeeds, so one failed night does not read
as healed the next morning. `job` carries the host name (`rbp0` or `rbp1`), which is what the relay's
card says. `backup-verify` still opens its own card on `JobFailed` that morning; that is **one
duplicate per incident, not per night**, because the relay swallows repeats of the same rule while its
card sits in Backlog or Doing. Demoting `JobFailed` to Discord-only was refused, because it would hide
every other failing Job in the cluster.

**`RestoreDrillOverdue`** (2026-11-22) is the only rule whose input is a hand-written date. The drill
log in [`../runbooks/restore.md`](../runbooks/restore.md) is prose in a repository, so the dates it
holds are rendered by the `prometheus` chart into a ConfigMap that every node-exporter pod mounts
read-only; the textfile collector serves them as
`homelab_restore_drill_timestamp_seconds{stream,drill,date}`, one series per row of that table. The
rule takes the newest row (`topk(1, …)`) and compares its age against **90 days** — three missed
monthly drills — in the **threshold**, not in PromQL: a false PromQL comparison returns an empty
vector, and this rule's `noDataState` is `Alerting`, so that shape would page on every recent drill.
A missing ConfigMap, a renamed metric or an evaluation error is exactly the silence it reports, and
that is why its no-data state is the opposite of every other rule here. Its `for` is 1 h because the
input changes once a month, so a short gate buys nothing. The message names the newest drill's date
and stream, so a firing rule reads as "the last drill was on this date", not as an anonymous stale
counter. **`[no value]` in that message means the log could not be read at all** — the ConfigMap or
the metric is missing — so the fault is the exporter, not a missed drill; the description says so,
and the proof is on card #406. When two drills share a UTC date, either stream may be named:
`topk(1, …)` breaks a tie arbitrarily, and the alert reports the newest *date*, not one stream.

**`SnapraidParityStale`** (2026-11-25) covers the other half of the same question, one layer below the
backups. SnapRAID keeps a redundant copy — the **parity** — of the six data disks on `nas`, and a
nightly run (a **sync**) brings that copy up to date; a disk lost while the parity is old costs every
write since the last finished sync. `ansible/roles/snapraid` writes the Unix time of each sync that
exited cleanly into `/var/lib/node-exporter/textfile/snapraid.prom`, and a second node-exporter on
`nas`, with **every default collector off**, serves that value as
`homelab_snapraid_last_sync_timestamp_seconds`. The chart is `snapraid-exporter`, at
`cluster/helm/monitoring/snapraid-exporter`.
Why a second exporter rather than the one already running: `--collector.textfile.directory` is a
**single** directory, and the DaemonSet's is `/restore-drills`; adding a host directory "beside" it is
not possible, and moving the drill log would break its refresh.

The value is a **timestamp, not an age**. The expression is
`time() - homelab_snapraid_last_sync_timestamp_seconds`, so a runner that stops makes the number grow
instead of freezing the last age it wrote, and the **7-day** comparison sits in the threshold for the
reason given under the drill rule. Seven days is a week of missed or failed nights, and longer than
the first full sync, which reads 13 TiB and resumes across nights. The rule never calls
`snapraid status`: it refuses while a sync holds the **content lock** (the lock a running sync keeps
on the array's own files), which is exactly when someone would want it. A **`[no value]` summary**
means the marker or the exporter is missing — this rule reports no data as Alerting — not that a sync
is slow: the runner's failure is a number that keeps growing, the exporter's is a number that is gone.

**`RenovateTokenExpiring`** (2026-12-10) reads a date GitHub publishes about a credential, the way
the certificate rules read a date from a certificate. Every authenticated GitHub call answers the
expiry of a fine-grained token in the `github-authentication-token-expiration` response header, and
nothing else exposes it — not the token's own page, which is the only source for its permissions. The
chart's second CronJob, `renovate-token-expiry`, calls `GET /user` daily with the Secret Renovate
already uses and writes the header into `/var/lib/node-exporter/textfile/renovate_token.prom` on
`nas` as `renovate_token_expiry_timestamp_seconds`; `snapraid-exporter` serves that directory, so the
series arrives without another exporter. The expression is
`renovate_token_expiry_timestamp_seconds - time()` and the **30-day** comparison sits in the
threshold, because a false PromQL comparison returns an empty vector and this rule reports no data as
Alerting. Thirty days is the renewal date the runbook already records: the token expires
2027-11-25 23:00 UTC, so the condition becomes true on 2027-10-26 and the rule fires an hour later,
the date [`runbooks/renovate.md`](../runbooks/renovate.md) names. The value is a **timestamp, not a
countdown**, so a job that stops leaves a number that still names the right expiry instead of one
that quietly shrinks. A **`[no value]` summary** means the marker or the exporter is missing — never
that the token is healthy. It carries `board: card`: the action is one renewal a year, and the card
is the record of it.

**`MergerfsBranchMissing`** (2026-12-10) watches the union the library is served from. `nas` presents
six ext4 disks, `/mnt/hdd0` to `/mnt/hdd5`, as one mergerfs mount at `/mnt/storage` — mergerfs calls
each disk in the union a **branch** — and every one of those mounts carries `nofail`, so a dead disk
cannot keep the host from booting (`ansible/roles/disks/defaults/main.yml`; the union mount carries it
too, in `ansible/roles/union/defaults/main.yml`). The trade is that a missing branch
is silent: the union still mounts, it is only smaller, and the media on that disk is gone from every
client. The rule fires on either of two readings. A branch with no filesystem mounted is
`absent()` of `node_filesystem_size_bytes` at that mountpoint; `absent()` carries its equality
matchers into the result, so the message can name the branch. A disk that **is** mounted but absent
from the union is the other reading: mergerfs reads its branch list once, when it is mounted, so a
branch that appeared afterwards stays out, and the union's size then sits below the sum of the mounted
branches. The two sums are compared with `sum()` on **both** sides, because an arithmetic between a
bare `sum()` and a labelled vector matches nothing and returns an empty result — measured while
building the rule. `noDataState: OK` is right because the healthy expression returns no series at
all, and the whole thing is gated on `up{instance="192.168.1.41:9100"} == 1` so a `nas` that is down
is `NodeDown`'s message and not seven at once. The six names are the rule's own, kept beside the
Ansible glob rather than read from it: a seventh disk added to `/mnt/hdd*` joins the union unwatched
until a seventh clause is added here.

The rule exists in Grafana's database and nowhere else, so its message is written down here for a
rebuild: summary `A branch disk is missing from the mergerfs union on {{ $labels.host }}`, and a
description naming `{{ $labels.branch }}` and `{{ $labels.reason }}` — "has no filesystem mounted" or
"is not carrying every mounted branch" — then what to do: restore the disk and mount the union again,
because mergerfs reads its branch list only when it is mounted.

**Proved the way it would fire** (2026-12-10): with one clause pointed at an unmounted path
(`/mnt/hdd6`) and the union comparison pointed at another filesystem, the rule went `pending` with two
alerts — `branch="hdd0"`, `reason="has no filesystem mounted"` and `branch="the union"`,
`reason="is not carrying every mounted branch"` — and returned to inactive after the expression was
put back. The healthy expression returns nothing against Prometheus. `for: 10m` is what a boot takes
to mount the branches, so `nas` coming up is not a page; severity `critical` because a branch with no
disk is a disk to replace, and the route opens the work item as well as messaging.

**`PodPending` and `PodNotStarting` split one symptom by cause.** `Pending` covers
two different faults: a pod that was never scheduled (unbound claim, node selector,
resource request) and a pod that was scheduled but whose container never started
(image pull, volume that will not mount, missing Secret). `kube_pod_status_phase`
cannot tell them apart, and the first version of `PodPending` asserted the first
cause in its message — which sent the investigation of `pgadmin` looking at claims
and node selectors while the real fault was a missing `pgadmin-oidc` Secret.
`PodPending` keeps the broad half: anything Pending in its first two hours,
`for: 15m`, and a message that now names both causes. `PodNotStarting` takes over
at the two-hour mark with no upper bound:

```
(kube_pod_status_phase{phase="Pending"} == 1)
  and on(namespace, pod) (kube_pod_status_scheduled{condition="true"} == 1)
  and on(namespace, pod) ((time() - kube_pod_created) > 7200)
  unless on(namespace, pod) kube_pod_deletion_timestamp
```

`PodScheduled` is what separates "never placed" from "never started", and `unless
kube_pod_deletion_timestamp` keeps a pod that is waiting on its own deletion out of
the count. The two rules hand over at exactly 7200 s, so a pod stays covered without
a gap and without two messages for one fault. A pod that is **unschedulable** is
still only covered for its first two hours: the six pods left unschedulable by the
Longhorn loss have sat that way for 72 days, and any rule without that ceiling would
page for them continuously. Deleting those workloads is what closes that gap, not a
wider expression.

`ScrapeTargetDown` excludes the Prometheus self-scrape and kube-state-metrics
targets; `MonitoringDown` and `KubeStateMetricsDown` own those two conditions, and
without the exclusion one dead component sent a critical and a warning at once. It
also covers the edge Pis' SMART (`:9902`) and Docker (`:9323`) exporters, which
`NodeDown` does not watch — that rule only sees their node exporter on `:9100`.
Those targets are static, so the alert names the instance IP rather than a host
label.

**Six rules added on 2026-11-18 watch data the cluster already had but nobody
alerted on.**

`SwitchDown` cannot use `1 - up`: mktxp is one exporter for two devices, and an
unreachable device simply stops publishing its series.
The rule wraps `absent()` once per `routerboard_address` and labels each term
with the switch name. That also covers mktxp itself dying: a vanished scrape
target produces no `up == 0` to alert on, so this rule is the only one that
notices. The three port rules read the same 838 series: `SwitchSfpDegraded`
fires on the 0/1 `rx_loss`/`tx_fault` bits, `SwitchTemperatureHigh` at 80 °C
(the fanless CRS326 sits in the high sixties, so 80 is the fault line, not the
normal), and `SwitchLinkFlapping` only when a port moves more than five
link-down events in an hour. A port with no cable is normal on both switches
(17 of the CRS326's 26 ports) and is never alerted on.

`LokiWriteFailing` and `GrafanaAlertEvaluationFailing` watch the observability
stack itself, which needed two scrape jobs that did not exist before that day.
Both use a 5-minute rate rather than `increase`, so a single rejected write or
one bad evaluation is not a page; `LokiSilent` remains the rule for total
silence.

**`GrafanaRelayDeliveryFailing` watches the fourth thing that can go quiet: the delivery itself**
(2026-12-10). Grafana marks a notification failed at its contact point and keeps no card, so a
`RELAY_TOKEN` rotated on one side, an empty `authorization_scheme`, or a Service name that moved loses
every card while the board simply stays empty — the `refused: no valid bearer token from …` lines of
this very run-up are the specimen. The rule reads
`grafana_alerting_notification_requests_failed_total{integration="webhook"}`, the counter behind the
`vikunja-alerts` webhook, and needs two branches because of how Grafana publishes it. The counter is
**registered only when it first increments**, so `increase()` sees nothing until it moves a second
time — true for a relay retried every `group_interval`, false for one alert that fired once and
resolved. The first branch is that `increase` over ten minutes; the second fires while the series is
younger than ten minutes (`count(…) unless count(… offset 10m)`), gated on Prometheus having been up
for 20 minutes so a Prometheus restart — whose fresh, empty history makes every series look new — does
not page. `for: 0s`, because the group already checks every five minutes.

It carries **no `board` label on purpose**: the path that opens a card is the thing that is broken, so
routing this rule to `vikunja-alerts` would fail too and increment the same counter, and the rule would
feed itself. `severity: warning` with no `board` label reaches `discord-homelab` through the default
route and stops there. The consequence is that **Discord is the only channel that can report it**, and a
broken Discord webhook is still unwatched — see *Known gaps*. Read the target the way the label is
written: `integration` is the contact point's *type*, not its name, so the rule watches every webhook
contact point — one today, `vikunja-alerts`.

`FluentBitDroppingLogs` (2026-11-22) is the third component's own counter: Fluent
Bit publishes on `fluent-bit.monitoring.svc:2020`, and the rule sums, over ten
minutes, the output batches abandoned after retries and the records dropped from
its logger queue. Both counters were unscraped until then, so the pipeline that
ships every line Loki stores could lose lines while every measurement was taken
from what did arrive.

`noDataState` is `OK` on every rule whose absence is not itself the signal, `MergerfsBranchMissing`
among them because its healthy expression returns no series at all. `Alerting` on no data is for the
rules that must report a missing value: `LokiSilent`, `RestoreDrillOverdue`, `SnapraidParityStale`,
`RenovateTokenExpiring`, `BackupCopyStale`, `SecurityStackBlind` and the five edge-VPN rules. `LokiSilent`'s expression returns
an empty vector when no lines arrive, `RestoreDrillOverdue`'s metric disappears with its ConfigMap,
and `SnapraidParityStale`'s disappears with the host marker — each exactly the condition it must
report — and the others are explained at their own entries.
`MonitoringDown`, `LokiSilent`, `RestoreDrillOverdue` and `SecurityStackBlind` also raise on
evaluation errors (`execErrState: Alerting`), so a Prometheus restart or a dead Loki produces one
message rather than none; every other rule, `SnapraidParityStale` included, keeps `execErrState: OK`,
because a query that fails is the monitoring stack's fault — `MonitoringDown` and
`GrafanaAlertEvaluationFailing` own that — while a *missing* value is the signal's, and the no-data
state is what reports it.

**The rule pattern matters.** A PromQL comparison such as `up == 0` returns the
value `0` when true, and the threshold condition is "above 0" — so it can never
fire. Rules must return a **positive value when firing**: `1 - up`,
`replicas - ready`, `0 - predict_linear(...)`, `1 - kube_node_status_condition`,
or an explicit `> 85` / `> 55` / `> 80` inside the expression. The original set
had `NodeDown` and `MonitoringDown` silently dead this way, and the retired
`DriveNeedsReplacement` survived only because the failing drive also reported
`exit_code = 32`.

**`NodeLinkDown` reads the hosts' journals, because no metric can see the fault
it watches.** A node's only uplink going down takes its exporter with it, so
there is no `node_network_carrier` sample to alert on while the link is cut. The
2026-11-26 switch reboots are the evidence: `nuc0` and `rbp2` (crs326) and then
`nas` and `streaming` (crs309) lost carrier, and the carrier series have **no
samples at all** during those windows — 7 days of history hold no zero on a node
uplink. The kernel does record the event in the node's
own journal, and Fluent Bit ships the line when the link returns
([`observability-conventions.md`](../observability-conventions.md#how-metrics-get-in));
the rule counts `Link is Down` over ten minutes, takes `_HOSTNAME` and the device
out of the message, and names both in the summary. It is `for: 0s` in the fast
group, so it fires at the first evaluation after the line reaches Loki — within
a minute of a flap, or the length of the outage later when the link was really
cut, which keeps the ten-minute window matched to the delay (a longer outage is
`NodeDown`'s). It is also the only rule that sees a 40-second drop on a node whose
own exporter was unreachable, which no scrape ever observes. Planned switch work
is the one expected fire: silence it for the window rather than weakening the
rule.

**`HostMachineCheck` (2026-12-05) reads the same journal for a fault no metric can see.** A machine
check is the processor reporting an error it found in itself; an uncorrectable one resets the
machine, and the kernel's error registers survive that reset, so an `mce: [Hardware Error]:` line
appears at the head of the boot that follows. The kernel's wording changed at 26.04: 6.8 writes
`Machine check events logged`, while 7.0 writes `CPU N: Machine Check: 0 Bank 5: …` instead. The
rule matches the shared prefix `mce: [Hardware Error]:` rather than either sentence, a correction
made on 2026-12-14 after the narrow rule missed `streaming`'s reset at 03:36:38Z that day: its boot
logged three kernel lines in the 7.0 shape and no `Machine check events logged` at all.
`streaming` did this at every reset between 2026-11-06 and 2026-12-03 — 11-06, 11-16, 11-17, 11-22,
12-01 and 12-03 — and each time the stack saw only `NodeDown` five minutes later. `node_edac_*`
cannot report it (it reads the memory controllers, not the processor's error banks), and `rasdaemon`
records nothing: it is installed (0.6.7) and running on `streaming`, but `ras-mc-ctl --status`
answers `drivers not loaded` because only `edac_mce_amd` is loaded, not `amd64_edac`. The journal is
therefore the only record. The rule counts that line over fifteen minutes,
groups by host taken from `_HOSTNAME`, and is `for: 0s` in the fast group like `NodeLinkDown`: a
reboot then names its own cause instead of arriving as an unexplained outage. A corrected error logs
the same line and does not reset the node; it is the same fault seen earlier, which is why the
severity is critical. Replayed for 2026-12-01 03:46 and 2026-12-03 02:53 the expression reads `1` for
`streaming`, and it returns nothing across the whole night of 2026-12-02; a temporary copy of the
rule with a query matching live `k3s` lines went `pending` → `firing` and was deleted afterwards.
It has since fired for real: at `2026-12-08T01:37:30Z`, 30 s after `streaming` reset again, with
`A=1` and `host=streaming`, and it returned to normal at `01:52:30Z` when the fifteen-minute window
closed. The whole boot was in Loki that time — 1624 kernel lines for `streaming` in
01:37:01–01:40:00Z, the same count `journalctl -k -b 0` gives on the host, the machine check
included. It fired again for the runtime machine check at `2026-12-13T12:04:17Z` (`MC17_STATUS …
Bank 17 is reserved`), then missed the reset at `2026-12-14T03:36:38Z`: the widened expression
replayed over that boot's fifteen-minute window reads `3` for `streaming`, and the old expression
read nothing.

**The drive rules split on 2026-11-25: one asks, one pages.** `DriveWorn` reads
life under 10 % or smartctl's exit bit 32 — a history of errors, with SMART still passing and no
sector waiting to be remapped — and tells a person once, because a worn drive can be replaced on a
quiet afternoon. `DriveFailing` reads the signals that mean move the data now: SMART failed, a
pending or offline-uncorrectable sector, or the exit-code damage bits. The split is why the
`/dev/sdf` silence could go: a warning that arrives once does not need suppressing.

**`DiskTooHot` uses one threshold per device class** (2026-11-25). A spinning or SATA drive warns
above 55 °C, an NVMe above 70 °C, because the number does not mean the same thing on the two: the
NAS's two 970 EVO Plus drives sit at 58–59 °C under normal load, their NAND sensor runs at 73–79 °C,
and Samsung's own warning threshold for the part is 81 °C. The single 55 °C limit fired eight times
in three days on hardware that was behaving. The expression tests each class inside the same
`label_replace` chain rather than duplicating it, so the host label still resolves exactly as before.
For an NVMe the usable reading is `smartprom_temperature` (the composite); `smartprom_temperature_sensor2`
is the flash sensor and runs much hotter.

The SATA branch also falls back to `smartprom_airflow_temperature_cel_raw` (2026-12-11), because some
drives publish the airflow attribute and no `temperature_celsius_raw` at all — both edge Pis' Samsung
870 QVO, for instance. It reads `_raw`, never the bare `smartprom_airflow_temperature_cel`: that is the
normalized attribute (68 on a drive whose raw reading is 32 °C), and comparing it to 55 would fire on
healthy hardware. Only `_raw` is a temperature.

**`GpuNotAllocatable` watches the scheduler resource, not the card.** The card stays usable through
the `nvidia` runtime class after a restart, so `GpuTemperatureHigh` and Plex are unaffected and
`nvidia-smi` still lists it; only `nvidia.com/gpu` on the node drops to 0, and a pod that requests
it stays `Pending`. The expression is `1 - kube_node_status_allocatable{resource="nvidia_com_gpu"}`
— kube-state-metrics rewrites the dots in the resource name to underscores, the series exists only
on a node whose device plugin registered the card, and the `nvidia.com/gpu.present` node label is
not available: kube-state-metrics adds node labels only for names in its
`--metric-labels-allowlist`, and none is configured (adding one is a non-goal). The rule is what
makes the accepted workaround safe:
[`runbooks/gpu-operator.md`](../runbooks/gpu-operator.md#the-gpu-drops-to-0-after-a-restart).

**`DiskReallocatingSectors`** uses a subquery,
`delta(max by (...)(metric)[1h:]) > 0`. The previous form without the colon was
invalid PromQL and never evaluated.

**Three rules added on 2026-11-20 watch the internet-facing side** — the three public names,
both DNS zones and the certificates a stranger is served. They read a `blackbox_exporter` on
`nas`, whose two static jobs, 3 + 22 targets and public-resolver choice are in
[`observability-conventions.md`](../observability-conventions.md#how-metrics-get-in). Their
procedure, including how to add a target: [`runbooks/cloud-monitoring.md`](../runbooks/cloud-monitoring.md).

`CloudTlsCertificateExpiring` is the one rule here whose value is **not** "higher means worse": its
value is the number of days remaining and it fires **below 21**, so a reader comparing it with its
neighbours — all of which return a positive number when firing — should expect the opposite shape.
It stays a warning at 21 days, matching `CertificateExpiring`, and lives in `homelab-core` because a
certificate is not an outage.

`CloudDnsCheckFailing` asserts the records mail needs (MX, SPF, DKIM, DMARC) at **every**
authoritative server the zone publishes, because a dead secondary is invisible to a probe that only
asks the primary. It requires the failure to be **sustained in the metric**: `max_over_time` across
20 minutes, which is four probes at the 5-minute interval. The signatures on 2026-12-03 and
2026-12-04 were single failed probes out of roughly 670 a week (99.85 % success); Prometheus holds a
failed sample for five minutes, so the earlier `1 - probe_success` form saw two evaluations and
cleared `for: 10m` on one scrape. The 20-minute window keeps a real outage — the `ashuvidz.com`
nameservers answered nothing for two hours on 2026-11-27 — while a public resolver's transient
does not page. `dns_ns_ashuvidz` is the exception: it asserts only that `ashuvidz.com`'s
delegation answers, not which provider answers it. The zone moved to OVHcloud on 2026-11-21 and the
probes followed on 2026-11-27; asserting the provider stays a separate decision, and the runbook
owns the target-list edit for a future move.

Because all three are `noDataState: OK`, a selector that stops matching looks exactly like a healthy
rule: the proof they still look at something is `count(probe_success{job="blackbox-http"})` = 3 and
`count(probe_success{job="blackbox-dns"})` = 22. A dead prober is the one case where that silence is
intended, and [`runbooks/cloud-monitoring.md` §8](../runbooks/cloud-monitoring.md#8-known-limits)
explains why.

**Five rules watch the router in front of everything.** Three were added on 2026-11-21, out of the
Traefik audit ([`audit/traefik-2026-11-21.md`](../audit/traefik-2026-11-21.md), card 542), and are the
first rules that read the router itself rather than the workload behind it; `CertificateExpiring`
was the only Traefik rule before them. The fourth, `TraefikPluginDisabled`, was added on 2026-12-10
with the CrowdSec AppSec cutover, and the fifth, `TraefikProviderNotDelivering`, on 2026-12-11 with
the provider canary in the router's chart.

- **`TraefikRouterErrorRate`** is the 5xx share per router. The ratio is built inside the PromQL and
  the 10 % comparison is inside the expression too, because the condition only tests "above 0" —
  a rule whose expression returns the raw ratio would fire on every router with any traffic, the trap
  under *The rule pattern matters*. Since 2026-12-05 the router must have handled **at least 50
  requests** in the 5-minute window: the earlier `0.01` request-per-second floor (0.6 a minute) admitted
  routers where one failure was a large share, and on 2026-12-04 one 5xx among nine Plex requests
  read as 11 % and fired. Below the count floor the router is excluded entirely rather than reported
  as 100 % failed.
- **`TraefikRouterLatencyHigh`** was a p95 above 1 s; since 2026-12-05 it is the **share of requests
  above 1 s**, on a router with at least 50 requests in the window. A percentile needs enough
  observations to mean something, and these routers carry very little traffic: on 2026-12-03 one
  request over 10 s out of 15 put the p95 at Traefik's top bucket and fired the rule four times in
  a quarter of an hour, while a busy router could have 5 % of its requests over 1 s and never trip a
  50 % share. The number to reach for is still "the app behind the route is queueing": Traefik itself
  adds microseconds. The p95 remains on the Traefik dashboard for the detail; the original 1 s
  threshold and the `76 ms` measurement behind it are unchanged. Since 2026-12-26 routers whose name
  starts with `litellm-` are excluded: an LLM request legitimately streams for seconds to minutes, so
  the rule fired on the gateway's router on 37 separate bursts between 2026-12-16 and 2026-12-26
  while the gateway was healthy (measured share above 1 s was 87.5 % with no fault). The gateway's
  own `LiteLLMGatewayLatencyHigh` watches time to first token above 15 s, which is the number that
  means the model is slow rather than the request simply being a generation.
- **`TraefikConfigReloadFailing`** reads the router's own error log in Loki, not Prometheus, and this
  is the part that changed on 2026-11-28. A refused configuration is a **dynamic** object Traefik
  read and could not resolve — a `Middleware`, an `IngressRoute` or a certificate resolver — and
  Traefik goes on serving the last good configuration, so the routes can still answer while the
  object that was just applied is not in effect. Traefik v3 exposes no failure counter, and
  `traefik_config_last_reload_success` is **not** left at zero by a refused object: the metric
  listener runs on every applied configuration, including one whose router failed to build, so the
  gauge advances and the Prometheus shape the rule used before could not see the fault at all. The
  evidence is the `ERR` line. The rule therefore counts the router's configuration-error lines —
  `does not exist`, `nonexistent certificate resolver`, `invalid rule`, `error while building`,
  `failed to load` — over 15 minutes, and `for: 10m` keeps one that is corrected quickly from
  paging.

  The **24 h no-successful-reload branch is gone**, and the measurement is why. On 2026-11-28 the
  rule fired at 07:50Z after `traefik_config_last_reload_success` had stood at
  `2026-11-27T07:38:28Z` for 29 hours. Nothing was wrong: the router had simply received no
  configuration change since the internal-zone migration finished, and 142 successful reloads had
  happened since the pod started. A quiet cluster reloads nothing, so the branch reported idleness
  as a dead watch. The gap it was trying to cover — a provider that stops delivering while the
  apiserver stays healthy — is recorded under *Known gaps* rather than kept as a false page.

  The rule carries `board: card`: a refusal leaves the router on a stale configuration, so the card
  is where the fix waits, with one Discord notice and no repeat for a year. It does **not** cover a
  Helm values file that fails to render, which never reaches Traefik (that is the deploy step's
  error, and until 2026-11-21 it failed silently; item 9 of `AGENTS.md` §7), or the `/metrics`
  endpoint being unreachable (card 531), which `ScrapeTargetDown` owns.

- **`TraefikPluginDisabled`** (2026-12-10) is the same shape one layer up: a Loki count of the
  router's own line, because no metric exists. The CrowdSec bouncer is a Go plugin the router builds
  at start-up, vendored in the chart since 2026-12-10 as a local plugin
  (`cluster/helm/platform/traefik/files/plugins/crowdsec-bouncer-traefik-plugin`), and a build that
  fails logs `Plugins are disabled because an error has occurred.` and carries on:
  `abortOnPluginFailure` is `false` on purpose, so no knob or route turns this into a
  500 for the rest of the cluster. The consequence is narrow but real — the authentik route names
  `kube-system-crowdsec-appsec`, so it answers 500 while the plugin is missing, and every SSO sign-in
  with it; the WAF (the web application firewall, CrowdSec's AppSec component) is gone even where a
  route still answers. The rule counts the line over the last hour in `kube-system/traefik`, `for: 10m`,
  `noDataState: OK` — a healthy router never writes it. It carries `board: card`, because the router
  stays up and the only other symptom is one route's 5xx share. The dashboard tile *CrowdSec plugin
  failures, 24 h* reads the same line over a day; the runbook is
  [`runbooks/crowdsec.md` § The WAF](../runbooks/crowdsec.md#the-waf).

- **`TraefikProviderNotDelivering`** (2026-12-11) closes the gap the 24 h branch could not, and the
  reason is the canary. A Kubernetes provider that stops delivering leaves the router serving its
  last good configuration: `/ping` answers 200, every existing route works, and the only symptom is
  the change that never arrives — a new route 404s, a deleted one keeps answering. Traefik v3
  publishes no failure counter, and freshness alone cannot tell this from an idle cluster, which is
  why the old branch fired on 29 quiet hours. The router's chart now carries a synthetic change: a
  `Middleware` named `traefik-provider-canary` whose `X-Provider-Canary` header a `CronJob` rewrites
  every ten minutes with that run's pod name (the kubelet expands the downward-API value into the
  args, so the image needs no shell). The Application excludes that one header from its diff:
  self-heal would otherwise revert the write inside the router's two-second debounce, and the router
  would see no change at all — measured 2026-12-11, two writes per run and no reload. The CRD provider
  builds every `Middleware` into the configuration, so each write is a configuration the router must
  apply and each application advances `traefik_config_last_reload_success`. An annotation bump on an unchanging object would **not**
  work: Traefik discards a provider message whose built configuration equals the last one
  (`reflect.DeepEqual` in `configurationwatcher.go`). The rule fires when the age passes 30 minutes
  **and** the canary's own last successful run is under 30 minutes (`and on()`), so an idle router
  and a probe that stopped writing both stay quiet; `JobFailed` covers a canary run that fails. Its
  blind spot is a canary job that never starts at all — suspended, deleted, mis-scheduled — which
  leaves the age rule with no evidence and no page, and is why the `CronJob` lives in the router's
  own chart rather than beside the backups. The first read on a page is the canary: `kubectl -n
  kube-system get cronjob traefik-provider-canary` and the newest Job under it, then the
  `Middleware`'s last written value. A provider that recovers catches up on its own; a dead watcher
  needs a router restart.

None of the five carries a `TraefikDown` twin, and none needs one: the `Deployment` is in
`kube-system`, so `CoreDeploymentDown` covers a router that stops running, and `ScrapeTargetDown`
covers the pod's `:9100` scrape going quiet while the pod still answers.

**The ten security rules** (six on 2026-11-25, `SecurityBouncerStalled` and
`AuthentikSignInSuccessAfterBurst` on 2026-11-26, `SecurityHeartbeatStalled` on 2026-12-11 and
`SecurityCapiLanBan` on 2026-12-12) are the ones whose job is a person rather than an
application; only the first five read a log rather than a metric. Nine sit in
`homelab-core-fast`; `SecurityExposureDrift` sits in `homelab-core` because its `for` is 10 minutes,
which is the split above, and a posture change is a slow fault that gains nothing from a 60-second
check.

| Rule | Reads | Why that threshold |
|---|---|---|
| `SecurityBanBurst` | `delta(sum(cs_active_decisions{origin="crowdsec"})[10m:1m])`, Prometheus | one or two bans a day is the normal rate; twenty decisions in ten minutes is a scenario matching a stream. The kernel set is not read: the first blocklist pull raises it by thousands in one step |
| `AuthentikSignInFailures` | `homelab_authentik_signins_15m{outcome="failure"}` | the exporter's own count, so the rule cannot disagree with the dashboard's tile |
| `AuthentikSignInSuccessAfterBurst` | `homelab_authentik_signins_15m_by_source{outcome="failure"} > 20` joined on `source` to `outcome="success" > 0` | the same twenty failures, plus the one event that turns a nuisance into a compromise; a measured typo burst is three |
| `HostSshBruteForce` | `{source="journal", unit="ssh"}` filtered to failed passwords | 4 in 24 hours across the whole cluster on the day it was written |
| `HostFirewallBlockBurst` | `{source="journal", unit="kernel"}` filtered to `UFW BLOCK` | about eight per five minutes per node is the background; 200 is a scan |
| `SecurityExposureDrift` | the exporter's three posture gauges | expected 0 ungated, 9 public hosts, 7 privileged controllers. Those two numbers are literals in the rule, in Grafana's database, and the readable copy is `cluster/helm/monitoring/grafana/export/security/rules.json`; the route count is published but not compared |
| `SecurityStackBlind` | the exporter's age, four families, the AppSec component's scrape, the `crowdsec-agent` DaemonSet's ready count, and the access-log count | ten minutes — no ten-minute window has ever held zero lines |
| `SecurityBouncerStalled` | `rate(cs_lapi_bouncer_requests_total[10m])`, Prometheus | 0.1 req/s is the normal poll, one every 10 s; zero across ten minutes is a dead stream, not a quiet one |
| `SecurityHeartbeatStalled` | `time() - cs_machines_last_heartbeat_timestamp` for machines whose pod is running, or `time() - cs_capi_last_pull_timestamp{type="lapi"}`, gated by the LAPI pod's age | agents heartbeat every few seconds, so five minutes is a stopped process, not a slow one; the CAPI pull runs every 2 h, so 2.5 h is a missed one, and a restarted LAPI reports `0` until its first pull |
| `SecurityCapiLanBan` | `homelab_crowdsec_capi_guarded_decisions`, or `homelab_crowdsec_allowlist_items{allowlist="homelab-lan"}`, both from the security exporter's LAPI read | the count is compared with 0 and the size with 8 — the list's measured size on 2026-12-11; both comparisons are `bool` so a missing list (0) fires instead of returning 0 |

**`SecurityBouncerStalled`** (2026-11-26) is the half `SecurityStackBlind` cannot see. The bouncer's
listener answers, the exporter is fresh and all three families are present — every green signal —
while the service has stopped asking the LAPI for decisions. The ban set on `streaming` then freezes:
new attacks are neither refused nor forgotten, and nothing else notices. The expression is
`1 - (sum(rate(cs_lapi_bouncer_requests_total[10m])) > bool 0)`, and the `bool` is the reason it
fires at all: a bare comparison keeps the sample's value, so a flat counter would return `0`, and the
condition tests "above 0" (the trap under *The rule pattern matters*). `bool` turns it into a clean
`1`. The rate window is ten minutes and the `for` is five more; a counter that disappears entirely
returns no sample, which this rule reports as NoData and stays quiet about, because the missing family
is `SecurityStackBlind`'s case — one fault, one message. The metric carries one series for the cluster,
so the message cannot name a host; the action is the bouncer's systemd unit on `streaming`.

**`SecurityHeartbeatStalled`** (2026-12-11) is the half neither `SecurityStackBlind` nor
`SecurityBouncerStalled` can see: an agent whose pod is Running and Ready but which has stopped
reporting to the LAPI — a NetworkPolicy, a refused re-registration, a wedged process — keeps every
readiness term green and keeps its own scrape alive, while the log it reads is no longer judged. The
first half is `time() - cs_machines_last_heartbeat_timestamp > 300`, but that family keeps an entry
for every machine that ever registered, including two agent pods removed hours earlier (measured
2026-12-11: 16 h stale). The query therefore joins each machine to `kube_pod_info` on the pod name and
counts only machines whose pod is actually running, with the LAPI's own entry kept by name because
its machine name is not its pod name; a leftover entry therefore cannot page
once per deploy. The second half is `time() - cs_capi_last_pull_timestamp{type="lapi"} > 9000`: the
pull runs on a fixed two-hour cycle, measured at nine pulls over three days between 7199.8 and 7200.3
seconds, so 2.5 h is a missed pull rather than a slow one. A freshly started LAPI reports `0` for
that timestamp, not the database's real last pull: on 2026-12-12 a restart at 21:36 skipped the pull
(its last one was 20:38, under the 1h30 skip) and scheduled the next for 23:33, and the rule fired at
21:42 because `time() - 0` is never small. The term therefore keeps a zero sample only while the pod
is under 2.5 h old — `time() - kube_pod_start_time{pod=~"crowdsec-lapi.*"} > 9000` — and reads a set
timestamp unguarded; a process that still has not pulled after 2.5 h is the missed pull this half
exists for. Both halves keep a `machine` label — the
CAPI term is relabelled `CAPI pull` — so the message names which one stopped. `for: 5m` and
`noDataState: OK`: a family that disappears is `SecurityStackBlind`'s case, and the runbook is
[`runbooks/crowdsec.md`](../runbooks/crowdsec.md).

**`SecurityCapiLanBan`** (2026-12-12) watches the one control that keeps the community blocklist off
the operator's own network. `homelab-lan`, the centralized allowlist in the LAPI database, filters a
CAPI pull before it inserts, and nothing in git or in a test can see that database. The exporter reads
the list and the active CAPI decisions through the LAPI with one machine credential, and compares each
decision's value with the list's own entries — overlap, not containment, so a ban on `10.0.0.0/8`
counts too. It publishes `homelab_crowdsec_capi_guarded_decisions` and
`homelab_crowdsec_allowlist_items{allowlist="homelab-lan"}`, and the rule is
`((sum(homelab_crowdsec_capi_guarded_decisions) > bool 0) + (sum(homelab_crowdsec_allowlist_items) != bool 8)) > bool 0`.
The halves are **added**, not `or`-ed: both are `sum()`s, so both sides carry an empty label set, and
`A or B` returns A's sample whenever A exists — a guarded count of 0 would suppress a size of 7, and
the one case the rule exists for would stay silent. Both comparisons are `bool`: a plain `!= 8`
returns the sample it matched, and a missing list reads 0. A failed LAPI
read raises in the exporter, so `homelab_security_exporter_last_success_timestamp_seconds` freezes and
`SecurityStackBlind` reports it rather than a zero. The eight values are recorded in
[`runbooks/crowdsec.md`](../runbooks/crowdsec.md), and the credential is a machine created by hand: a
bouncer key reads decisions but not the allowlist. No credential means no CAPI family, and the pod
says so once at start-up — `SecurityStackBlind` reads the missing family, so the guard is never
silently off: creating the Secret is a deploy step, not a preference.

**The two Pi-hole rate-limit rules** (2026-12-09) watch the edge Pis, which sit outside the cluster.
`pihole-exporter` cannot see the event: its `/api/stats/summary` and `/api/info/metrics` carry no
per-client rate-limit state. Pi-hole's own FTL log does, as `Rate-limiting <ip> for at least <n>
seconds`; a Fluent Bit service on each Pi tails `/var/log/pihole/FTL.log`, keeps only those lines and
their `Ending rate-limitation` pair, and pushes them to Loki under `{job="pihole-ftl", host="rbp0"|
"rbp1"}` (`ansible/pi/hosts-pi.sh` renders the config, the push route's allow-list already names both
Pis). Two rules rather than one because one LogQL query cannot say "one long episode or three short
ones" without a cross-query join. The expressions are:

```logql
# PiholeRateLimitSustained — one episode lasting at least ten seconds
sum by (client, host) (count_over_time({job="pihole-ftl"} |= "Rate-limiting"
  | regexp "Rate-limiting (?P<client>[0-9a-fA-F:.]+) for at least (?P<secs>[0-9]+) seconds"
  | secs >= 10 [5m])) > 0

# PiholeRateLimitRepeated — three short episodes for the same client
sum by (client, host) (count_over_time({job="pihole-ftl"} |= "Rate-limiting"
  | regexp "Rate-limiting (?P<client>[0-9a-fA-F:.]+) for at least (?P<secs>[0-9]+) seconds"
  [5m])) > 2
```

The `sum by (client, host)` is what drops the captured `secs` from the series identity: without it,
three episodes of 10, 20 and 60 seconds are three series of one, and the repeated rule never crosses
its threshold. The client capture accepts IPv6 as well as IPv4, because the Pis listen on `::` too.
The 10-second floor is what stays quiet for a burst that crosses the configured per-client limit
(10000 queries/minute since 2026-12-10, raised from the 1000 default) at the end of a window; both
name the client in the annotation and the Pi in `host`. The stream starts when the operator runs
`sudo hosts-pi.sh setup rbp0` and `rbp1`, so until that run the rules read no data and stay quiet
(`noDataState: OK`).

**`PiholeClientRateHigh` sees the demand the refusal rules cannot** (2026-12-11, card #1450). The two
rules above fire only after FTL has refused a client; a host between the busiest ordinary client
(176 queries/min) and the 10000 limit loads the Pi silently. `pihole-exporter` cannot show it:
`pihole_top_sources` is a 24-hour rolling count, so a client at a steady rate changes it by nothing
and `rate()` reads zero. The exact record is FTL's long-term `queries` view, which a new
`hosts-pi.sh rate` oneshot counts per client over the fully-flushed minute `[now-120, now-60)` and
writes to the Pi's node-exporter textfile; the existing static `rbp0`/`rbp1` jobs scrape it. The rule
is:

```promql
max by (client, job) (avg_over_time(pihole_client_queries_per_minute[5m])) > 5000
```

`for: 2m`, warning, naming the client and the Pi in `job`. 5000 is half the limit: a sustained rate
above it will reach 10000 and turn into refusals, and the warning names the host to look at before
that happens. The refusal rules stay the primary signal — this one is the early view, and it is
silent for the first one or two minutes after a burst because that is FTL's flush interval, not a
scrape delay.

**The two Pi-hole liveness rules** (2026-12-10, card #867) answer a different question from the
rate-limit pair: is the Pi still there at all? `PiholeDnsDown` is a resolver probe — a
`blackbox-pihole` job asks each Pi's own `192.168.1.22:53` / `192.168.1.38:53` every minute, and
the rule fires when `probe_success` is `0` for five. That is the path a LAN client takes, so the
alert means what a client experiences, and it does not involve `pihole-exporter` at all. Two
questions are asked of each Pi, because since card #872 the path has two halves (card #1507):

- `check: "public"` asks `example.com` A. Pi-hole forwards it to its own Unbound recursor, so a
  failure is the recursor (`127.0.0.1#5335`) or the Pi's `:53` listener — no public name resolves
  for any client using that Pi.
- `check: "lan"` asks `grafana.kub.internal` A, which Pi-hole answers itself from
  `02-my-wildcard-dns.conf` (the `address=/kub.internal/192.168.1.46` override), so the query never
  reaches the recursor. A failure is the local answers being lost — the file unread because
  `FTLCONF_misc_etc_dnsmasq_d` is off, or the mount missing — and every `*.kub.internal` name then
  fails while the internet still resolves. This is the 2026-11-27 regression class, and nothing
  else watches it.

The public failure alone means the recursor; the LAN failure alone means dnsmasq's own answers;
both at once is the Pi. The `check` label carries which one, and the description names it. The
public check can lag by one TTL — five minutes for `example.com` — after the recursor stops,
because Pi-hole keeps serving the cached answer until it expires, which is also what a client gets;
the LAN check reads the override rather than a cache, so it flips on the first probe.
The port is probed rather than the recursor, deliberately: Unbound publishes no Prometheus
metrics of its own, and a scrape target would need a second container, `unbound-control` on the
host's loopback and its own credential to answer "how much" — a question nobody asks at 3 a.m.
Whether the house resolves is the question, and the probe answers it on the path a client takes.
`PiholeExporterFailing` reads the exporter's own warning lines instead, per `host`:

```logql
sum by (host) (count_over_time({job="fluent-bit", service_name="pihole-exporter"}
  | regexp "contacting pihole-(?P<host>rbp[01])\\.kub\\.local" [10m])) > 5
```

Both rules exist because of a trap in the exporter's design. It refreshes its gauges **only on a
successful fetch** (`internal/pihole/client.go`, `CollectMetrics` returns before `setMetrics` on
error), so a Pi that answered once and then rejects the password keeps exporting its last numbers
rather than going absent. `absent(pihole_dns_queries_today)`, the shape the card proposed, therefore
sees only a Pi that never answered in that pod's lifetime — the deploy-time 401 and nothing after
it. The log rule has no such hole: a sustained failure writes one warning per minute, so more than
five in ten minutes is the sustained case, while the isolated blips the exporter already produces
(two on 2026-11-26, one on 2026-12-03, one per Pi when Caddy restarted on 2026-12-10 at 16:23Z)
stay below it. The exporter publishes no `pihole_up` series; that name in the card was a guess.

**`SecurityStackBlind` is the rule that makes the other six believable**: each of them reports an event, and this one reports that nobody is watching for events. It is the only rule here with two
datasources, so it is a classic condition over two queries rather than one expression —
`A > 0 || B < 1`, where `A` is the Prometheus half (exporter older than 600 s, a family missing, the
AppSec scrape gone, or an agent pod of the `crowdsec-agent` DaemonSet not ready) and `B` the Loki
half (access-log lines in 10 minutes).

The agent term was added on **2026-12-04**, after the failure it exists for had already happened. On
2026-12-03 at 01:54 the `streaming` agent pod died; its `wait-for-lapi-and-register` init container
then re-ran `cscli lapi register` under the pod's old machine name and the LAPI answered
`403 Forbidden: user 'crowdsec-agent-dnqj7': user already exist` for forty hours. Every family below
stayed green: the AppSec pod on `nas` was still publishing `cs_parser_hits_ok_total`, so the
family-wide `absent()` could not see that one of two agents had stopped parsing the router's log.
`SecurityBanBurst` cannot cover it either — it reads this installation's decisions, and a set of zero
bans is the normal state, not a fault. The rule now compares the DaemonSet's ready count against its
desired count, which follows a third node on its own, and alerts when kube-state-metrics publishes no
ready count at all. It compares with `!= bool` rather than `<`, and that matters: a plain comparison
keeps the left sample's value, so `0 < 2` — every pod of the DaemonSet down — is a sample of `0`,
which the rule's `A > 0` reads as healthy. The one outage that takes the whole DaemonSet was the one
case the comparison missed; the `bool` turns it into a `1`. The provocation is in
[`runbooks/crowdsec.md`](../runbooks/crowdsec.md#an-agent-that-will-not-start).

**The AppSec term was added on 2026-12-10** (card #1239), because the WAF is the one component whose
death has no other symptom: the middleware is fail-open, so the sign-in page keeps answering, and a
dead WAF produces no refusal and no rule hit — the very signals a WAF alert would read. The term is
`absent(cs_features{feature="waf",type="appsec"})`, and its selector is the whole point. The LAPI and
both agents also publish `cs_features{feature="waf"}`, valued `0` — it is the feature they do not run
— so the bare `absent(cs_features{feature="waf"})` stays green while the AppSec pod is in pieces
(four series measured on 2026-12-10, one of them `type="appsec"`). `type` is the pod label every
series from that component carries, so the series disappears exactly when its scrape does. The proof
is the ninth in
[`runbooks/crowdsec.md`](../runbooks/crowdsec.md#the-proofs-run-once-when-each-piece-was-built-and-re-run-when-its-config-moves):
pointing the AppSec pod's scrape annotation at a dead port leaves it Running and Ready while Prometheus
records `up = 0`, the `cs_features` series expires, `A`'s Prometheus half returns a `1`, and the rule
fires after its five minutes — with the sign-in page answering the whole time, which is the failure
the term exists to report.

Both halves end in `or vector(0)`, and that is not decoration. On the first evaluation the rule sat
**Pending (NoData) on a healthy cluster**: `A` returns nothing when everything is fine, a classic
condition over an empty query is NoData, and this rule's `noDataState` is `Alerting` because a dead
exporter looks exactly like NoData. `or vector(0)` gives the healthy case a `0` to compare against, so
NoData now means what it should. `SecurityExposureDrift` had the same shape for a different reason: an
`or` chain of three comparisons returns nothing when the posture is correct, so it is written as a sum
of absolute deviations from the expected counts, which is `0` when nothing moved and always a sample.

The node is **not** a label on the journal stream — Fluent Bit ships `unit` and `source`, and
`_HOSTNAME` stays inside the JSON line. The two host rules therefore read
`| json | label_format host=_HOSTNAME`, and a rule that forgets it reports all four nodes as one
number with no way to say which one. The journal input selects `_COMM=sshd` rather than a unit name
for the same class of reason: Ubuntu socket-activates sshd, and a unit filter would ship nothing on
exactly the hosts where a guesser is most visible.

**`SecurityAttackSustained` was retired on 2026-11-26, after one day.** It had been proved the way this
page asks for on 2026-11-25 — threshold temporarily lowered to `> 0`, the message named the live address
(`45.138.12.215 was refused 2 times in 10 minutes`), both receivers were notified, and the relay opened
card **768** on the `alerts` board — and the next day's rule history showed why it should not exist:
seven firings in seven hours, each a different address, each held above the threshold for 7–11 minutes,
and every one of them already banned at the firewall by CrowdSec. It reported that the internet scans,
which is not something a person acts on. The per-address record is the dashboard's *Top addresses
refused* panel, and `SecurityStackBlind` already reports the failure that matters, a detector that
stopped. The Discord message cannot be read back from here: the webhook is a secure field and no bot
token exists, so card 768 is the artifact this repository keeps.
`SecurityStackBlind` was proved by stopping the detector: `kubectl -n security scale
deploy/crowdsec-agent --replicas=0` removed the agent, `cs_parser_hits_ok_total` went stale five
minutes later, the rule went `pending` and then fired, and scaling it back resolved it. That is the
one proof that is not an expression, and it is the one worth doing: it shows that a dead detector
reaches a person. The agent is a DaemonSet since 2026-12-02 (card 1227), so that command no longer
applies — a DaemonSet has no replica count. The same proof is now a patch of its `nodeAffinity` to a
hostname no node carries, which leaves both pods Pending and stops the parsing; ArgoCD's self-heal
reverts the patch, so the proof is a window rather than a state you can leave behind.

**Silences** (each has an expiry and a comment):

- Until 2027-03-01: `host="streaming"`, `severity="warning"`,
  `__alert_rule_uid__="cg433wfzcwiyob"` — the node runs at its thermal ceiling and
  the cooling fix is deferred
  ([`2026-11-13-streaming-overheating-deferred.md`](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-13-streaming-overheating-deferred.md)).
  The rule still evaluates, still reports `firing`, and still shows on the Health
  dashboard.
- Until 2027-03-01: the same matchers with `host="nuc0"` — the chassis is too small
  for its CPU, the condition is accepted
  ([`2026-11-13-nuc0-throttling-accepted.md`](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-13-nuc0-throttling-accepted.md)),
  and the action it would ask for (a new node) is already the plan.
  `NodeTemperatureHigh` is one host-agnostic rule, so a silence per host beats
  narrowing the expression.
- **Removed 2026-12-08 — the qbittorrent-exporter silence was no longer needed.** Until then it read
  `alertname="ScrapeTargetDown"` with `app_kubernetes_io_instance="qbittorrent-exporter"` and hid 106
  firing/resolved transitions in four days while qBittorrent's Web UI stalled (2026-11-25: 627
  failed scrapes in 24 h, the target down 28 % of 48 h, every scrape at the exporter's 5 s timeout).
  The app moved to `nas` that evening and the exporter answered in 0.086 s again from 23:43, so the
  24-hour gate was met long before the silence's 2026-12-09 end. On 2026-12-08 the slowest scrape of
  the last 24 h was 0.16 s and none failed, so it was deleted
  ([`docs/qbittorrent-webui-stalls.md`](../qbittorrent-webui-stalls.md), board card 777).
- **Removed 2026-11-25 — the silence on `DriveNeedsReplacement` went with the rule.** The drive
  `nas /dev/sdf` is still known dead and waiting on a replacement
  ([`docs/audit/ansible-hosts.md`](../audit/ansible-hosts.md)), but it is now a `DriveWorn` warning
  that asks once a year rather than a critical that had to be muted.
- **Removed 2026-11-19 — the silence on `nfs-ssd` can go.** Until then one silence read
  `pod=~"nfs-ssd-nfs-subdir-external-provisioner-.*"`: that pod could not mount
  `192.168.1.41:/mnt/ssd0/nfs` because the export did not exist on `nas`, it belonged to no chart
  and no ArgoCD Application, and `PodNotStarting` reported it every few hours. The workload was
  uninstalled with `helm uninstall nfs-hdd nfs-ssd -n default` and its class is gone, so delete the
  silence in Alertmanager rather than renewing it.

The `alertname="ScrapeTargetDown", namespace="media-stack"` silence was **removed
on 2026-11-13**, together with its narrow `pod=~"qbittorrent-exporter-.*"`
revision: the exporter was replaced and now answers, the rule has no match, and
only the notification was ever suppressed. A media exporter that breaks from now
on will notify.

A silence changes notification delivery, not alert state. A silenced rule still
reports `firing` on the Health dashboard.

**The five LiteLLM rules joined on 2026-12-16** (card 1687) and all sit in `homelab-core` with
`for: 15m`, `severity: warning`, `noDataState: OK` and `execErrState: OK`, because the target is
scraped every 5 minutes and the lane is a ticket, not a page. Every rate window is 20 minutes — four
scrape intervals — so the expression has enough samples to mean anything. Each was exercised through
Grafana's evaluation pipeline as a muted `TEST:` copy in the fast group: all five went `pending` to
`firing` and back to inactive when the expression was cleared, with the label-carrying summaries
rendering (`build` for the deployment rule, `opencode` for the budget rule), and the copies were
deleted afterwards. The live rules evaluate to no data on the healthy gateway (`inactive`, `health:
ok`).

The generic `TraefikRouterLatencyHigh` excludes routers named `litellm-*` for the same reason a
generation takes longer than its 1 s threshold: the gateway's latency is covered by
`LiteLLMGatewayLatencyHigh` on time to first token, so the Traefik rule does not fire on ordinary
long answers.

- **`LiteLLMGatewayErrorRate`** reads `litellm_proxy_failed_requests_metric_total` divided by
  `litellm_proxy_total_requests_metric_total`, not failed over failed-plus-total: the total counter is
  incremented in the failure hook as well as the success path, so failed is already a subset of it.
  The share threshold is 10 %, with floors of 2 failures and 10 requests in 20 minutes. Measured over
  the 24 hours to 2026-12-16: the largest 20-minute failure count was 4.25 and the largest share on
  a window with at least 10 requests was 0; without the floors, one failed request among five would
  read 20 %. A caller 4xx counts here too, so the description tells the reader to check the exception
  class.
- **`LiteLLMGatewayLatencyHigh`** alerts on p95 time to first token above 15 s, not on whole-request
  latency: a streaming generation legitimately runs minutes (measured p95 of whole-request latency
  median 60 s, 90th percentile 132 s, peak 291 s over 24 h), while time to first token had p95
  median 6.4 s, 90th percentile 10 s and peak 23 s in one short midday episode. The 15 s line is a
  little over twice the median, with a floor of 5 requests in 20 minutes; the dashboard still charts
  whole-request p95/p99 beside it for context.
- **`LiteLLMFallbackStorm`** fires when successful fallbacks exceed 80 % of deployment attempts over
  20 minutes with at least 10 attempts. The free twin's 429 is routine and the router falls back by
  design; measured peak fallback share over 24 h was 52.7 %, so 80 % means nearly every attempt is
  being carried by a later wallet.
- **`LiteLLMDeploymentUnavailable`** is the no-healthy-deployment signal per lane: at least 2 failed
  deployment attempts and zero successful responses in 20 minutes. It reads the attempt and failure
  counters by `requested_model` rather than `litellm_deployment_state`, because that gauge is set from
  the last event and keeps a stale outage value on one of two label series for the same deployment;
  the traffic-based condition reports what a caller feels.
- **`LiteLLMKeyBudgetLow`** reads the remaining virtual-key budget gauge and stays inactive while it
  is `+Inf`. No key has a spend budget configured today, so it is dormant by design; it is the hook
  for the card's "key approaches its budget" case. The calendar-line half of that request is not
  built: the wallet pacing CronJob was removed in `d11f2346`, provider accounts cap themselves, and
  LiteLLM holds no monthly spend limit to alert against.

**The four LLM quota rules joined on 2026-12-31** (card #2257) and sit in `homelab-core`. They read
the metrics from the `json-exporter` probes of the provider APIs
(`cluster/helm/monitoring/json-exporter/`), not LiteLLM's own counters: `LLMQuotaNearLimit` reads
`opencode_go_*_percent` and the CommandCode used/cap pairs; `LLMCreditsLow` reads the CommandCode
credit gauges and the DeepSeek USD balance; `LLMQuotaEndpointDown` reads `up` on the three static
quota jobs; and `LLMQuotaDataStale` reads the latest sample's age through a subquery over
`timestamp(...)` and adds `absent_over_time`, so a series that disappears altogether fires as well
as one that stops moving. All four are warning and inactive until the chart is synced and the keys
exist in `monitoring/json-exporter-keys`. The 15-minute and hourly scrape intervals are longer than
Prometheus's 5-minute lookback delta, so every value rule and the dashboard panels wrap the gauges
in `last_over_time(...[2h])`; that keeps them stable between scrapes and makes the `for:` windows
measurable.

- **`LLMQuotaNearLimit`** uses 85 % for both providers, below the 100 % at which requests start
  failing, and labels the window so the summary names which quota is filling. Both CommandCode
  ratios clamp the cap to avoid a divide-by-zero when a window has no cap.
- **`LLMCreditsLow`** alerts under 5 in the provider's own unit: credits for CommandCode, USD for
  DeepSeek. It is separate from the window rules because prepaid credits can run out while every
  rolling window still reads low usage.
- **`LLMQuotaEndpointDown`** waits 30 minutes — two 15-minute scrape cycles — before alerting, and
  does not alert on absent targets: a missing job is `LLMQuotaDataStale`'s job, so a renamed scrape
  job still shows somewhere.
- **`LLMQuotaDataStale`** allows 1 hour for the 15-minute jobs and 2 hours for the hourly DeepSeek
  scrape, and carries `noDataState: OK` and `execErrState: Alerting`: absence is reported as data by
  `absent_over_time` rather than by treating NoData as firing, so the normal gaps between sparse
  scrapes do not alert while a broken expression is still loud.

**`GitHubActionsQuotaNearLimit` joined on 2027-01-01** in `homelab-core`. It reads the
`github_actions_*` gauges from the hourly `github-actions-quota` json-exporter job and alerts at
80 % of the account's included minutes (`last_over_time(...[3h])` covers the hourly scrape) or on
any paid minutes used, which means the allowance is gone. It carries `noDataState: OK`, so it stays
silent while the optional `github-billing` Secret is absent; a wrong or expired token shows as
`up == 0` on the job in Prometheus.

**The five Minecraft rules joined on 2026-12-17** (card #420) and all carry
`severity: warning`, `noDataState: OK` and `execErrState: OK`. Two sit in
`homelab-core-fast` — `MinecraftTargetDown` and `MinecraftRestarting` — and three
in `homelab-core` — `MinecraftTpsLow`, `MinecraftMsptHigh` and
`MinecraftDataFilling`.

- **`MinecraftTargetDown`** reads both scrape targets in namespace `minecraft`
  (`up{namespace="minecraft", app_kubernetes_io_name="minecraft-server"} == 0 or
  absent(up{namespace="minecraft", app_kubernetes_io_name="minecraft-server"})`).
  The `up == 0` branch catches a scrape that fails while the pod exists; the
  `absent()` branch catches a pod that was scaled to zero or deleted, whose
  targets simply stop answering. It was proved on the running beta on
  2026-12-17: the Deployment was scaled to 0 at 05:45:19, the graceful stop
  removed the targets by 05:47:51, the rule went `pending` at 05:48:51 and
  `firing` at 05:50:53; the Deployment was scaled back to 1 at 05:50:54, the pod
  was 2/2 and the rule back to `inactive` by 05:51:56. `DeploymentDown` dropped
  its `minecraft` exclusion the same day because the chart now sets
  `replicaCount: 1`; no separate Minecraft deployment rule is needed.
- **`MinecraftRestarting`** fires when the `minecraft-server` container has
  restarted at least three times in an hour while the pod still exists
  (`increase(kube_pod_container_status_restarts_total{...}[1h]) >= 3 and
  on(namespace, pod) (kube_pod_status_phase{...} == 1)`, `for: 5m`).
  `RestartStorm` already watches five restarts in an hour for every pod and
  `PodCrashLooping` watches `CrashLoopBackOff`; this one is the earlier warning
  for the game server.
- **`MinecraftTpsLow` and `MinecraftMsptHigh`** both require
  `and on(server) (mc_players_online > 0)`: Paper pauses ticking with nobody
  online, so the TPS and tick-duration series stop and zero players never fires
  either rule. `MinecraftTpsLow` reads
  `min_over_time(mc_tps{window="1m"}[5m]) < 18` rather than one scrape; the MSPT
  rule reads
  `histogram_quantile(0.95, sum by (le, server) (rate(mc_tick_time_seconds_bucket[5m]))) > 0.05`
  so one slow tick does not page. Both hold for 10 minutes. On the running beta
  on 2026-12-17 they read TPS 20.00 and MSPT p95 4.76 ms.
- **`MinecraftDataFilling`** watches streaming's `/mnt/ssd0` filesystem at 80 %
  used for 30 minutes, not a per-claim value: `local-path` claims publish no
  `kubelet_volume_stats_*` bytes (see
  [`metrics.md`](metrics.md#what-prometheus-throws-away-before-storing)), and
  `/mnt/ssd0` is the filesystem that really bounds the 20 GiB
  `minecraft-server-data` claim. It read 6.71 % on 2026-12-17. The generic
  `DiskFillingUp` also watches this filesystem at 85 %; this rule is the earlier
  warning for the Minecraft data path.

## Known gaps

- **LiteLLM has no wallet calendar-line alert, and its gateway rules are silent while no request
  flows.** The pacing job and its calendar line were removed in `d11f2346`; LiteLLM only knows what
  it has spent (the in-process counters reset on a pod restart and the dashboard sums them over
  24 h). `LiteLLMKeyBudgetLow` is dormant because no virtual key carries a budget.
  Provider quota and prepaid balance are watched separately by the four `LLMQuota*`/`LLMCreditsLow`
  rules through the provider APIs since 2026-12-31, so the gateway being idle does not hide a filled
  or empty wallet. `LiteLLMGatewayErrorRate` and `LiteLLMGatewayLatencyHigh` need requests in their
  20-minute window, so an idle gateway cannot fire them; a dead pod is covered by `DeploymentDown`
  and `PodCrashLooping`, and the scrape target by `ScrapeTargetDown`. LiteLLM logs only at `WARNING`,
  so INFO request history exists only in the admin UI and its PostgreSQL spend log, not in Loki.

- **The host journal reaches Loki, and the node is not a label.** Since 2026-11-25 Fluent Bit reads
  each node's own journal, selected to `sshd` (`unit="ssh"`) and to kernel messages (`unit="kernel"`,
  which is where ufw logs) — the change that added the security detection, and the rules that
  read it are above (`NodeLinkDown`, `HostMachineCheck`, `HostSshBruteForce`,
  `HostFirewallBlockBurst`). Two things are still out: the two edge Pis run compose stacks rather than the
  DaemonSet, so their journals and their Docker logs are nowhere in the cluster — the one exception
  is the backup unit, whose journal the host pushes itself under `{job="pi-diagnostics", host=...}`
  on a failed run and when `hosts-pi.sh logs` is run on it — and the hostname inside each line
  (`_HOSTNAME`) is not a stream label, so a rule has to extract it. The other units
  on every node stay unshipped by decision, and the volume is sized in
  [`log-budget.md`](log-budget.md#the-host-journal-first-numbers).
  `node` exists only on the container streams, so `{node="streaming", unit="kernel"}` matches
  **nothing** — a query on the journal selects on `unit` and `source`, then filters `_HOSTNAME`
  after `| json`. Reading it by `node` cost one investigation its premise on 2026-12-08: the line was
  already in Loki and `HostMachineCheck` had fired on it.
- **The bouncer rule proves a poll, not an accepted one.** `SecurityBouncerStalled` fires when
  `rate(cs_lapi_bouncer_requests_total[10m])` reaches zero, which is the bouncer process gone or
  hung. The metric carries `bouncer`, `route` and `method` and no status, so a bouncer holding a
  revoked or wrong key still polls every ten seconds, is refused every time, and bans nothing while
  the rule stays green. The LAPI's log (`kubectl -n security logs deploy/crowdsec-lapi | grep 401`)
  is what names that case; no rule reads it.
- **The success-after-a-burst rule sees one window and one shape.** `AuthentikSignInSuccessAfterBurst`
  reads the exporter's per-source family: a source with more than 20 failures in fifteen minutes that
  also signed in inside the same fifteen minutes. Two cases stay invisible by construction. A slow
  spray — five attempts an hour against the same account — never reaches twenty in one window, and a
  success twenty minutes after the burst falls out of it. And the label is a salted pseudonym, so the
  message cannot print the address: it names the failure count, and the address is read in authentik's
  Events page or the gated access log. The family carries the twenty busiest repeatedly failing
  sources; `homelab_authentik_signins_by_source_omitted` says when the cap left one out.
- **`EdgeVpnSplitBrain` waits ten minutes on purpose.** A handover can show both hosts at `1` in
  adjacent scrapes while the address moves, so the rule sits on the same ten-minute gate as the other
  edge-VPN rules rather than in the fast group. The runbook's manual check — two hosts at `1` across
  several scrapes — remains the way to confirm it before restarting anything.
- **`EdgeBackupBroken` cannot see a host that stops publishing.** Its series exist only while the Pi
  writes them, and `noDataState` is `OK` like every other rule here, because "no data" is otherwise
  the same reading as "`monitor` was never run on this host". A Pi that is off is `NodeDown`'s (it
  reads `up` for all six exporters); the hole left is a live host whose textfile went missing, and
  the `pi_backup_timer_*` series cannot report it either, since they live in the same file.
- **`PVCFillingUp` is blind for `local-path` claims.** The rule is NFS-only by
  construction; why the metric cannot exist for a `local-path` claim is in
  [`metrics.md`](metrics.md#exporter-quirks). The node filesystem rule covers the
  same disk, at a coarser grain.
- **Backup freshness is covered, backup *contents* are covered for one row only.** `BackupStreamStale`
  says a stream stopped advancing, `BackupJobAbsent` says a job is gone or never succeeded,
  `PostgresDumpStale` and `PostgresDumpAbsent` say the same about the dump producer, and
  `JobFailed` says a run failed. The verifier adds one content check, because the dumps are the only
  copy of every database: the `postgres-dumps` row fails the night when the newest `nodes-nas`
  snapshot holds no `*.dump` under it. No rule proves a file restores — the
  drills in [`../runbooks/restore.md`](../runbooks/restore.md) are the only proof of that: three
  read-only restores on 2026-11-21, the destructive put-back onto Sonarr's live claim and a read of
  all four repositories from a laptop on 2026-11-22, and the etcd snapshot restored into a throwaway
  K3s the same day ([`../runbooks/restore-etcd.md`](../runbooks/restore-etcd.md)).
  `RestoreDrillOverdue` makes the habit fail loudly when it stops, but it reads a date the operator
  writes, so it does not prove a drill happened.
- **A Traefik provider that stops delivering was not watched; it is since 2026-12-11.**
  `TraefikConfigReloadFailing` reads the router's error log, so it sees a refused object and nothing
  when the Kubernetes watch merely stops feeding one. The provider canary and
  `TraefikProviderNotDelivering` close it: the `CronJob` in the router's chart forces a configuration
  every ten minutes, and the rule reads the reload age against it. What remains uncovered is a
  canary that never runs at all, and a watch that delivers some objects but not others. `ScrapeTargetDown`
  covers the metrics endpoint, not the watch.
- **No vulnerability scanning.** Nothing reports which CVEs affect the running
  images, so there is no metric to alert on. Design and cost are recorded in
  [`superpowers/specs/2026-11-14-vulnerability-alerting-design.md`](../superpowers/specs/2026-11-14-vulnerability-alerting-design.md);
  it is deferred, not built.
- **No GPU XID/ECC alert.** The NVIDIA exporter on this cluster does not publish
  those families; only temperature, utilisation and frame-buffer use exist.
- **Every Deployment is covered; StatefulSets and DaemonSets outside the core
  namespaces are not.** `CoreDeploymentDown` covers kube-system, monitoring and
  argocd; `MediaDeploymentDown` covers `media-stack` with no exclusions; and
  `DeploymentDown` covers every other namespace, `minecraft` included since its
  exclusion was removed on 2026-12-17 when the chart's `replicaCount` became 1
  (card #420). `CoreStatefulSetDown`
  and `CoreDaemonSetDown` still read only the core namespaces, so a StatefulSet
  or DaemonSet that goes down elsewhere shows up only through
  `PodCrashLooping`, `PodPending`, `PodNotStarting` or `RestartStorm`. `JobFailed`
  covers every Job; recyclarr is no longer one, and its staleness rule now reads
  the server's own counter (2026-12-04). The other CronJobs fail loudly but a run
  that never starts is silent.
- **A failed Argo CD sync is still unalerted.** `ArgoAppRenderFailing` watches
  comparison: an Application whose manifests cannot be generated. A sync operation that runs and fails
  leaves `operationState.phase: Failed` and is visible on the Applications dashboard, but Argo CD
  sets `SyncError` only in conditions the controller has been told to publish, and only
  `ComparisonError` is listed. Listing it would be a second rule with its own noise, and a failed
  sync is usually one Kubernetes refusal with the object and the message in the event — the dashboard
  is the better reader. The card's other candidate, a share of failed repo-server requests, is no
  longer available either: it would read `grpc_server_handled_total`, which is one of the families
  the scrape drops. The automation switch is a different failure and is covered:
  `ArgoAppAutoSyncOff` reports an Application whose sync is off, which leaves it `Synced` and
  silently waiting rather than failed.
- **qBittorrent's `cross-seed` alias is a literal ClusterIP.** The pod keeps
  `dnsPolicy: None`, so `hostAliases` maps `cross-seed` to `crossSeedServiceIP`
  in the chart. If that Service is recreated with a new IP, the completion hook
  fails silently; re-check the value.
- **`RestartStorm` counts container restarts, so a process restarting inside its container is
  invisible.** The kubelet restarts the container; a supervisor inside it (`s6`, `tini`, a shell
  loop) restarts the process, and `kube_pod_container_status_restarts_total` never moves. On
  2026-12-12 Sonarr's process was restarted every few seconds for hours — 708 `Bootstrap: Starting`
  lines in 89 minutes — while the pod read `2/2 Running, 0 restarts` and no rule fired; the only
  visible symptom was the exportarr sidecar answering HTTP 500 (card #753, and the trap row in
  [`runbooks/ubuntu-upgrade.md`](../runbooks/ubuntu-upgrade.md)). No generic signal exists for it:
  the detection is the application's own start line in Loki (see that row), one expression per app.
- **Alerting is a single point of failure**: Grafana evaluates and delivers. If
  Grafana, Prometheus or `nas` goes down, no message is sent. The operator
  accepts this risk (watchdog declined on 2026-11-12).
- **A failed Discord delivery is still silent.** `GrafanaRelayDeliveryFailing` reads the `webhook`
  counter, so a broken `discord-homelab` webhook is the one delivery whose failure sends nothing: the
  rule would have to report its own channel. Covering it with the same expression
  (`integration=~".+"`) is possible and was declined, because the message would only ever arrive when
  Discord worked.
- **The textfile directory's writers are not watched.** `RenovateTokenExpiring` and
  `SnapraidParityStale` both trust a file under `/var/lib/node-exporter/textfile` on `nas`, and one
  pod that can mount that host directory can rewrite either. There is no read-only writer and no
  signature, by design: the alternative is an exporter with its own credential path. The directory is
  root-owned, so the reachable set is pods that already run as root on `nas`.
- **The Renovate token's permissions are not watched.** `RenovateTokenExpiring` reads the expiry
  from a response header; GitHub publishes nothing about the granted permissions, so a token quietly
  narrowed to read-only would keep the alert quiet and make Renovate fail on the first write. The
  token's page at the provider is still the only source for its scopes, and
  [`runbooks/renovate.md`](../runbooks/renovate.md) records them by hand.
- **No metrics for the NFS provisioners**, and the Pi-holes' own counters are only what the
  exporter last read. Their liveness is covered since 2026-12-10: `PiholeDnsDown` probes each Pi's
  own `:53` for a public and a LAN name (card #1507 added the second), and `PiholeExporterFailing`
  reads the exporter's warnings from Loki, while a rate-limit episode is an event
  (`PiholeRateLimitSustained`, `PiholeRateLimitRepeated`). **The Unbound recursor has no scrape
  target of its own, by decision** (card #1507): it publishes no Prometheus metrics, and the probe
  already reports the failure a client sees when it stops. What no rule reads is whether Pi-hole is
  still blocking: `pihole_status` goes to `0` when blocking is disabled on a Pi that keeps
  answering, and nothing alerts on it.
- **Two switches are covered, and their identity strings are wrong.** The CRS326
  calls itself `CR326` and the CRS309 keeps the default `MikroTik`, so the rules
  and the Network dashboard map `routerboard_address`, not the identity. Any
  other MikroTik device is missing from mktxp's config, which is a Secret: adding
  one is a Secret edit, not a chart edit.
- **Fluent Bit's counters are scraped now, but a silent retry loop is not a drop.** The `:2020`
  Service is read since 2026-11-22, so `FluentBitDroppingLogs` sees batches abandoned after retries
  and records dropped from the logger queue. A pipeline that retries forever without ever failing
  or dropping is still seen only when `LokiSilent` fires, ten minutes later.
- Dashboards and rules are not in git. Their database is no longer unbacked up — the `grafana` claim
  is one row of the nightly `nodes-nas` stream — but a restore brings back a database, not a
  reviewable change, so a rule is still edited through the API and written down here. Two exports are
  the exception, and they are **copies**: snapshots in
  `cluster/helm/monitoring/grafana/export/traefik/` and `export/security/` to read in a pull request
  and to restore after a wipe. Nothing applies them; the database stays the authority.

## Changing things

- Alert rules: `GET/POST /api/v1/provisioning/alert-rules`, groups under
  `/api/v1/provisioning/folder/homelab/rule-groups/homelab-core-fast` and
  `…/homelab-core`. A rule changes group with one `PUT` to its own endpoint,
  carrying the new `ruleGroup`; the group endpoint then sets the interval.
  Delivery is `/api/v1/provisioning/contact-points` and `/api/v1/provisioning/policies`.
  To test one rule without waiting for its group: `POST /api/v1/eval` with `{condition, data}` from
  its own object — the Traefik rules were checked that way on 2026-11-21, and it is the same check as
  validating the PromQL by hand.
- Testing a contact point: use its **Test** button. Grafana 13 has no working
  HTTP test route for a receiver created through the provisioning API — the
  legacy paths return 404, and the `/apis/notifications.alerting.grafana.app`
  route answers "Receiver not found" because the webhook lives in the legacy
  store and its URL is a redacted secure field.
- Validate every PromQL expression against Prometheus before saving it. The
  `DiskReallocatingSectors` bug is what skipping this costs.
- Never `kubectl apply` a dashboard or rule; nothing in the repo produces them.
  Never `kubectl` at all on this workstation: the harness blocks it and the MCP
  account is read-only. Use the HTTP APIs above.
