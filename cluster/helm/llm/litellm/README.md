# litellm

LiteLLM gateway: one OpenAI-compatible endpoint in front of the model provider accounts, so
OpenCode names a lane and the gateway decides which wallet pays.

## Upstream

- Website and docs: https://docs.litellm.ai/
- Source: https://github.com/BerriAI/litellm
- Image: `ghcr.io/berriai/litellm`, pinned to an explicit release tag and digest in `values.yaml`

LiteLLM's core is MIT. Its `enterprise/` directory carries a separate proprietary licence and is
not used by this chart. The gateway runs one replica with no local claim; all state lives in the
shared PostgreSQL instance in `databases`.

## How this chart is deployed here

Not with `helm install`. ArgoCD renders it from `cluster/argocd/projects/llm/litellm.yaml`, using
the chart in this directory and `values.yaml` next to it. The release name is the Application name,
`litellm`, so the objects are the Service and ServiceAccount `litellm`, the ConfigMap
`litellm-config`, and the two hand-made Secrets `litellm` and `litellm-db` in namespace `litellm`.

```bash
helm template litellm cluster/helm/llm/litellm --namespace litellm
```

## What the values control

| Value | Purpose | Default |
|---|---|---|
| `image.repository`, `image.tag` | Image, tag and multi-arch digest. | `ghcr.io/berriai/litellm`, `v1.113.5@sha256:929120…` |
| `strategy` | Must stay `Recreate`: the pod mounts a config volume. | `Recreate` |
| `service.port`, `container.port` | Gateway listener and Service port. | `4000` |
| `ingressRoute.*` | Traefik CRD routing: host `litellm.kub.internal`, `websecure`, `lan-only`, internal TLS; `web` redirects. | enabled |
| `env` | Non-secret variables inline; a change rolls the pod. | `TZ`, `LITELLM_LOG=WARNING`, discrete `DATABASE_*` |
| `extraEnv` | Secret-backed `DATABASE_PASSWORD` from `litellm-db`. | one item |
| `envFrom` | The `litellm` Secret holding the master key, wallet keys and admin UI credentials. | `litellm` |
| `podAnnotations` | Prometheus scrape annotations for the `/metrics` endpoint on 4000. | scrape and slow scrape, port 4000, path `/metrics` |
| `nodeSelector` | Pinned to `nuc0`, the general catalogue node. | `kubernetes.io/hostname: nuc0` |
| `probes.*` | Startup and liveness on `/health/liveliness`, readiness on `/health/readiness`. | enabled |
| `securityContext` | Runs as the image's own uid 65532, drops all capabilities, no privilege escalation, runtime seccomp; pod AppArmor `Unconfined` for the Prisma child stop. | non-root |
| `resources` | Scheduler reservation and memory limit. | request 768Mi, limit 2Gi |

The workload is pinned to `nuc0` because it is a small network service with no GPU or large disk
need, next to authentik, Vikunja and Koillection. The gateway is memory-hungry rather than
CPU-hungry: the workstation container measured 1.21 GiB working set under live sessions on
2026-12-15, so the limit is 2 GiB and the request leaves 768Mi for the scheduler. There is no CPU
limit, per the house rule. Re-measure after a week on the cluster:

```bash
set -a; . ~/.config/secrets/homelab.env; set +a
curl -sG --cacert ~/.config/secrets/kub-local/local-ca.pem \
  -u "ops:$PROMETHEUS_AUTH_PASSWORD" https://prometheus.kub.internal/api/v1/query --data-urlencode \
  'query=max_over_time(container_memory_working_set_bytes{namespace="litellm",pod=~"litellm-.*",container="litellm"}[1h])/2^20'
```

## Configuration and secrets

`files/config.yaml` is copied from the workstation's `~/projets/scripts/litellm/config.yaml`; it
carries the lane list, fallback chains, cooldowns, 180-second request timeout, `store_model_in_db`
and the reader-lane fallbacks. It contains no secret: every key is an `os.environ/` reference.
The chart renders it as ConfigMap `litellm-config` and mounts it at `/app/config.yaml` through a
`subPath`. A `subPath` mount does not update in place, so a config change takes effect on the next
pod roll; the Deployment's `checksum/config` annotation makes that roll automatic on the next sync.
Restart the pod after editing the ConfigMap by hand.

Two Secrets are expected in namespace `litellm`, created by hand and never committed:

| Secret | Keys | Read by |
|---|---|---|
| `litellm` | `LITELLM_MASTER_KEY`, `OPENCODE_GO_KEY`, `COMMANDCODE_KEY`, `DEEPSEEK_KEY`, `KILO_KEY`, `UI_USERNAME`, `UI_PASSWORD` | the pod's `envFrom` |
| `litellm-db` | `password` | `DATABASE_PASSWORD` through `secretKeyRef` |

The values are the same ones the workstation `.env` held. `LITELLM_OPENCODE_KEY` is not a
server-side key: it is the virtual key OpenCode presents and lives in the OpenCode environment and
the pacing job. The gateway's database is the `litellm` role and database on the shared PostgreSQL
instance, created before the first sync by [`docs/runbooks/postgres-add-database.md`](../../../../docs/runbooks/postgres-add-database.md)
with `APP=litellm`, `APP_NS=litellm`, `APP_SECRET=litellm-db` and `APP_SECRET_KEY=password`
(whose Step 5 appends the row to the runbook log). The
network policy values file `cluster/helm/platform/network-policy/values/litellm.yaml` and
`values/databases.yaml` carry the two directions of the PostgreSQL allow.

The pod runs with AppArmor `Unconfined` because Ubuntu 26.04's container profile denies a process
signalling its own child: Prisma's `prisma migrate deploy` cannot stop its schema-engine child and
the pod never leaves startup. `postgres` and `flaresolverr` carry the same exception, and card #750
removes it once the host profile is fixed.

The reader lanes `review`, `deep` and `audit` are DB-stored deployments rather than config entries
so the pacing job can block one wallet's copy; on a fresh database run `seed_reader_models.py`
from `~/projets/scripts/litellm` against the cluster gateway once (or restore the workstation's
LiteLLM database). The pacing script and its systemd timer also need their base URL changed from
`127.0.0.1:4000` to `https://litellm.kub.internal`; until then pacing still polls the workstation.

## Route and gate

`litellm.kub.internal` is served over `websecure` by an `IngressRoute` with `internal-tls` from the
`traefik-gate` chart, and the plain-HTTP twin redirects. It carries `kube-system-lan-only` and no
authentik gate on purpose: every client authenticates with a bearer key (master key for the admin
API, virtual key for OpenCode), which is the credential the gateway checks itself and which an
authentik redirect would break. The host stays off the public list because the gateway holds every
provider key.

The same port serves `/metrics` because the Prometheus callback is enabled in `files/config.yaml`.
Prometheus scrapes it through the `kubernetes-pods-slow` job by annotation; the metrics carry
hashed key ids and model labels, never a key value. The readiness endpoint reports PostgreSQL
reachability, while liveness asks only whether the process answers, so a database blip does not
restart the gateway.

## Backup

The gateway has no PersistentVolumeClaim: its configuration is this chart and its state is the
`litellm` database on the shared PostgreSQL instance. The nightly `postgres-dump` CronJob enumerates
every database and dumps `litellm` alongside the others, so the existing `postgres-dumps` row in
`cluster/helm/backup/values.yaml` covers it; there is no claim row to add. Restoring it is
[`docs/runbooks/postgres-restore.md`](../../../../docs/runbooks/postgres-restore.md).
