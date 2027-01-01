# recyclarr

recyclarr copies the TRaSH Guides' recommended settings into Radarr and Sonarr: quality profiles (the
ranking of resolutions and sources), custom formats (rules that describe a release's properties, such
as "prefer x265" or "avoid cam rips"), quality size limits and file naming.

**Version 9 is a server, not a command.** It listens on 7982 for its API, serves health probes and
Prometheus metrics on 7983, and runs the syncs itself on a cron schedule. That is the change this
wrapper makes: the chart used to be a `CronJob` running `recyclarr sync` once a day, and it is now a
`Deployment` rendered by the upstream chart.

## Upstream

- Website and docs: https://recyclarr.dev/
- Source: https://github.com/recyclarr/recyclarr
- Chart: https://github.com/recyclarr/charts (published as `oci://ghcr.io/recyclarr/charts/recyclarr`)

The image comes from GHCR, `ghcr.io/recyclarr/recyclarr`. Docker Hub carries the same build; upstream
publishes to both.

## How this chart is deployed here

This is a wrapper chart (pattern D in `AGENTS.md`): `Chart.yaml` pins the upstream chart to one exact
version, and `values.yaml` holds every override. ArgoCD runs `helm dependency build` at sync time, so
`charts/` and `Chart.lock` are not committed.

ArgoCD renders it from `cluster/argocd/projects/media-stack/recyclarr.yaml`; the release name is the
Application name, `recyclarr`.

Objects rendered:

| Object | Name | Owner |
|---|---|---|
| Deployment | `recyclarr` | upstream chart |
| Service (7982 API, 7983 management) | `recyclarr` | upstream chart |
| ServiceAccount, no token | `recyclarr` | upstream chart |
| ConfigMap `settings.yml` | `recyclarr-settings` | upstream chart, content from this chart's values |
| PersistentVolumeClaim | `recyclarr-config` | **this wrapper** |

The wrapper renders the claim itself because the upstream chart only accepts an *existing* claim name.
Without the template ArgoCD would see the claim as no longer desired and prune it from under the running
pod. The name, storage class and size are the claim the v8 CronJob wrote, so the volume is kept.

There is no IngressRoute and nothing is published. The API is reachable only on the Service inside the
cluster.

```bash
# what the cluster will render, exactly
helm dependency build cluster/helm/media-stack/recyclarr
helm template recyclarr cluster/helm/media-stack/recyclarr --namespace media-stack
```

## What the values control

Everything the upstream chart reads sits under the `recyclarr:` key; the wrapper's own `configClaim:`
sits outside it.

| Value | Purpose | Default |
|---|---|---|
| `recyclarr.image.tag` | Image tag. Pinned, never `latest`. `appVersion` must equal it. | `9.0.0` |
| `recyclarr.apiKey.existingSecret` | Secret holding the server API key. **Must exist before the first start.** | `recyclarr-api-key`, key `api-key` |
| `recyclarr.settings.content` | `settings.yml`: the cron schedule and the log-file switch. | `0 6 * * *`, no log files |
| `recyclarr.env` | `TZ` (the cron expression is in system time) and `NO_COLOR`. | `Europe/Paris`, `1` |
| `recyclarr.extraVolumes` / `extraVolumeMounts` | Mounts `recyclarr.yml` from the Secret over `/config/recyclarr.yml`. | Secret `recyclarr`, key `recyclarr.yml` |
| `recyclarr.persistence.state.existingClaim` | The state claim the server mounts at `/state`. | `recyclarr-config` |
| `recyclarr.persistence.data.enabled` | Guides and logs. Off: they are an `emptyDir` and start empty. | `false` |
| `recyclarr.podAnnotations` | Prometheus scrape on the management port. | scrape, slow, `7983`, `/metrics` |
| `recyclarr.nodeSelector` | Node pin; must be the node that holds the claim. | `kubernetes.io/hostname: nuc0` |
| `recyclarr.resources` | Request and memory ceiling for a resident process. | `50m`/`256Mi` request, `512Mi` limit |
| `configClaim.*` | The claim this wrapper renders. | `recyclarr-config`, `local-path`, `128Mi` |

## Two Secrets, both created by hand

`recyclarr.yml` is not written by the chart. It comes from the Secret `recyclarr`, key
`recyclarr.yml`, mounted read-only at `/config/recyclarr.yml`. The chart does not template or validate
the YAML.

Version 9 also requires an API key of at least 32 characters, or it refuses to start. It is a second
Secret, also never in git:

```bash
kubectl -n media-stack create secret generic recyclarr-api-key \
  --from-literal=api-key="$(openssl rand -hex 32)"
```

**Create `recyclarr-api-key` before the Application syncs this chart.** A missing Secret leaves the pod
in `CreateContainerConfigError`; there is no fallback and no generated key.

The API key is only used by clients that call the API — the server itself reads it from the mounted
file on every request. Nothing outside the cluster calls it today, so no client has to be configured.

## Configuration and state

`recyclarr.yml` is the default config file at the configuration directory root, which is why it mounts
at `/config/recyclarr.yml` rather than in `configs/`. A change to the Secret does **not** reach the
running pod: the mount uses `subPath`, and the server reads its config only at startup. Restart the
Deployment after editing it:

```bash
kubectl -n media-stack rollout restart deploy/recyclarr
```

The claim `recyclarr-config` is mounted at `/state` and holds what must survive a restart: the sync
state (which Sonarr and Radarr resources recyclarr created) and the server's job history.

**The layout changed between 8 and 9.** Version 8 kept state in a `state/` subdirectory of the claim and
its data in the claim root. Version 9 mounts the claim root as the state directory and keeps data
(guide clones, logs) in an `emptyDir` at `/data`. The old `state/` subdirectory is left in place and
ignored; on first start the server re-adopts the Sonarr and Radarr resources **by name**, which is
upstream's documented recovery path. Nothing in the *arr databases is touched.

The claim is a `local-path` volume on **`nuc0`**, so the pod pins to that node. The claim is in the
backup matrix (`cluster/helm/backup/values.yaml`), unchanged: same name, same node.

## Schedule

`0 6 * * *` with `TZ=Europe/Paris`: a fixed 06:00 Paris sync, all year, at the hour the CronJob used to
fire. The server does not run a sync it missed while it was down; it waits for the next scheduled slot.
A sync already running when the next slot arrives makes that slot be recorded as skipped.

## Probes, metrics, logs

The upstream chart probes `/livez` (startup and liveness) and `/readyz` (readiness) on the management
port 7983. Both answer 200 once the server listens; they do not check Sonarr or Radarr, so an *arr
outage never restarts the pod — it shows up as a failed sync in the job history and its logs.

The management port also serves Prometheus metrics at `/metrics` without a key. Prometheus in this
cluster discovers pods by annotation (no Operator, so the chart's `serviceMonitor` stays off), and the
wrapper sets the five `prometheus.io/*` annotations. They are on the 5-minute job (`scrape_slow`)
because the only recyclarr series is a sync duration that changes at most once a day. The
`allow-recyclarr` NetworkPolicy opens 7983 to the monitoring Prometheus only; without it the target
came up and stayed down against `default-deny-ingress`.

**`RecyclarrNotSucceeding` reads the server's own counter since 2026-12-04**, not the CronJob KSM
series the old chart had:

```
increase(sum by (namespace, recyclarr_sync_job_status)
  (recyclarr_sync_job_duration_seconds_count{recyclarr_sync_job_status="succeeded"})[26h:5m]) < 1
```

`NoData` is OK: a missing series means the server is not scraped, and the pod rules cover that. The
rule lives in Grafana's database, not in git.

The counter carries a per-pod label, and the Deployment rolls with `Recreate`, so a new pod starts the
counter from zero. The `sum by` runs **before** `increase` for that reason: the old pod's flat series
plus the new pod's first sample otherwise add up to no visible step, and the rule fired about 26 h
after the last counted sync on 2026-12-08 while daily syncs were succeeding. Aggregating first makes
the new counter read as a reset, which `increase` counts, so a rollout no longer opens a blind spot.

**Log level is a known debt.** The contract asks for warnings and errors. Version 9's `settings.yml`
has `server.logging` with `format` and `files` only — there is no level key, and the environment has
no level variable (`RECYCLARR_CONFIG_DIR`, `DATA_DIR`, `STATE_DIR`, `API_KEY`, `NO_COLOR` are the
documented ones). The server logs at its own default. `logging.files: false` keeps the second copy out
of the data directory; Fluent Bit ships stdout to Loki. Recorded here rather than adding a variable
that does nothing.

## Configuration health

Checked on 2026-12-04, the first day v9 ran: the live `recyclarr.yml` validates against upstream's v9
config schema with no errors, and `recyclarr sync` finished all four instances (series, anime, movie,
movie-anime) with status `Succeeded` and no changes. Two debts the v8 page recorded are gone — the
deprecated `replace_existing_custom_formats` key is no longer in the Secret, and `movie-anime`'s
`Original` profile exists on its Radarr. If either returns, it is a change in the Secret, not the
chart.

## Upgrading

Renovate bumps `recyclarr.image.tag` and the dependency version together; it cannot bump
`Chart.yaml`'s `appVersion`, so check the pair on every upgrade
(`hack/check-app-version.sh --only recyclarr`). The wrapper's own `version` moves independently.

A future major of the upstream chart can change the runtime again. Read its release notes before
moving the dependency; the v9 server change is why this page exists.

## Files

| File | Purpose |
|---|---|
| `Chart.yaml` | Wrapper metadata, `appVersion`, and the pinned upstream dependency |
| `values.yaml` | Every override above, with the reason each non-obvious default exists |
| `templates/persistentvolumeclaim.yaml` | The state claim the upstream chart only references |
| `templates/NOTES.txt` | The two Secrets, the first sync, and what state moved |
