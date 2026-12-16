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
`litellm`, so the objects are the Service and ServiceAccount `litellm`, the ConfigMaps
`litellm-config` and `litellm-pace-script`, the Deployment `litellm`, the CronJob `litellm-pace`,
and the four hand-made Secrets `litellm`, `litellm-db`, `litellm-pace` and `litellm-oidc` in
namespace `litellm`.

```bash
helm template litellm cluster/helm/llm/litellm --namespace litellm
```

## What the values control

| Value | Purpose | Default |
|---|---|---|
| `image.repository`, `image.tag` | Image, tag and multi-arch digest. | `ghcr.io/berriai/litellm`, `v1.113.5@sha256:929120…` |
| `strategy` | Must stay `Recreate`: the pod mounts a config volume. | `Recreate` |
| `service.port`, `container.port` | Gateway listener and Service port. | `4000` |
| `ingressRoute.*` | Traefik CRD routing: host `litellm.kub.internal`, `websecure`, `lan-only`, internal TLS; `web` redirects; `denyPathPrefixes` keeps `/metrics` and `/openapi.json` off the router. | enabled |
| `env` | Non-secret variables inline; a change rolls the pod. | `TZ`, `LITELLM_LOG=WARNING`, discrete `DATABASE_*`, the authentik OIDC endpoints and role mapping, and the root/UI redirect flags |
| `extraEnv` | Secret-backed `DATABASE_PASSWORD` from `litellm-db` and `GENERIC_CLIENT_SECRET` from `litellm-oidc`. | two items |
| `envFrom` | The `litellm` Secret holding the master key, wallet keys and admin UI credentials. | `litellm` |
| `podAnnotations` | Prometheus scrape annotations for the `/metrics` endpoint on 4000. | scrape and slow scrape, port 4000, path `/metrics` |
| `nodeSelector` | Pinned to `nuc0`, the general catalogue node. | `kubernetes.io/hostname: nuc0` |
| `probes.*` | Startup and liveness on `/health/liveliness`, readiness on `/health/readiness`. | enabled |
| `securityContext` | Runs as the image's own uid 65532, drops all capabilities, no privilege escalation, runtime seccomp; pod AppArmor `Unconfined` for the Prisma child stop. | non-root |
| `resources` | Scheduler reservation and memory limit. | request 768Mi, limit 2Gi |
| `pace.*` | Wallet pacing CronJob: schedule, timezone, gateway URL, pinned image, limits and history. | every 10 minutes `Europe/Paris`, `http://litellm.litellm.svc.cluster.local:4000`, python 3.12-alpine by digest, request 32Mi, limit 128Mi |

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
carries the lane list, fallback chains, one-minute cooldowns, the 110-second request timeout
(below OpenCode's 120-second chunk limit so a stalled hop fails over before the client gives up),
`store_model_in_db`
and the reader-lane fallbacks. It contains no secret: every key is an `os.environ/` reference.
The chart renders it as ConfigMap `litellm-config` and mounts it at `/app/config.yaml` through a
`subPath`. A `subPath` mount does not update in place, so a config change takes effect on the next
pod roll; the Deployment's `checksum/config` annotation makes that roll automatic on the next sync.
Restart the pod after editing the ConfigMap by hand.

Four Secrets are expected in namespace `litellm`, created by hand and never committed:

| Secret | Keys | Read by |
|---|---|---|
| `litellm` | `LITELLM_MASTER_KEY`, `OPENCODE_GO_KEY`, `COMMANDCODE_KEY`, `DEEPSEEK_KEY`, `KILO_KEY`, `UI_USERNAME`, `UI_PASSWORD` | the gateway pod's `envFrom`; the pacing CronJob reads `LITELLM_MASTER_KEY` and `DEEPSEEK_KEY` through `secretKeyRef`. `UI_USERNAME` and `UI_PASSWORD` stay in the Secret but the password form is rejected while SSO is configured |
| `litellm-db` | `password` | `DATABASE_PASSWORD` through `secretKeyRef` |
| `litellm-pace` | `LITELLM_OPENCODE_KEY`, `DISCORD_WEBHOOK_URL` | the pacing CronJob's `LITELLM_OPENCODE_KEY` and `DISCORD_WEBHOOK_URL` through `secretKeyRef` |
| `litellm-oidc` | `CLIENTSECRET` | `GENERIC_CLIENT_SECRET` through `secretKeyRef`; the same value is `LITELLM_CLIENT_SECRET` in `authentik-sso` so the blueprint's `!Env` can read it |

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
LiteLLM database).

## Wallet pacing CronJob

`files/pace.py` runs in the CronJob `litellm-pace` every ten minutes (`Europe/Paris`, pinned to
`nuc0`, 128Mi memory limit, no Kubernetes API token). It reads `GET /spend/logs` from the gateway at
`http://litellm.litellm.svc.cluster.local:4000`, compares each wallet with its calendar line, and
keeps the pacing behaviour the workstation timer had: a wallet at or above the line loses its hops
from the virtual key's `models` list and its reader deployments are blocked in Postgres; the metered
DeepSeek valve is never removed; any error exits non-zero and leaves the key untouched. It recreates
a missing virtual key from `LITELLM_OPENCODE_KEY`, posts one Discord message per transition and
DeepSeek low-balance change, and keeps its small pacing state in the virtual key's LiteLLM metadata
so a fresh CronJob pod needs no claim, no state file and no Kubernetes API token. The gateway
database's backup therefore covers the state too; no row is added to the backup matrix. A change to
the script rolls the next run through the `checksum/pace-script` annotation. Tests live in
`hack/tests/test_litellm_pace.py`.

Each run is a short-lived pod, and the namespace's policy admits it to the gateway on 4000 and to
HTTPS 443 outside the cluster and the LAN (DeepSeek's balance API and Discord); the gateway's ingress
rule admits the pace pod back on 4000. Its pod label `app.kubernetes.io/component: pace` separates it
from the gateway (`component: gateway`), so neither pod inherits the other's network grants.

The workstation timer (`~/projets/scripts/litellm/litellm-pace.timer`) may stay enabled until the
cluster CronJob has succeeded twice; while both run they keep separate previous state, so a wallet
transition or DeepSeek bucket change can post its Discord message twice. The key and block writes are
idempotent. Disable and remove the workstation timer once the cluster runs are proven.

## Route, SSO and gate

`litellm.kub.internal` is served over `websecure` by an `IngressRoute` with `internal-tls` from the
`traefik-gate` chart, and the plain-HTTP twin redirects. It carries `kube-system-lan-only` and no
`authentik-forwardauth` middleware: browser sign-in is LiteLLM's own generic OIDC client against
authentik, so a gate in front would be a second prompt and still carry no identity. The host stays
off the public list because the gateway holds every provider key.

The OIDC provider and application live in
`cluster/helm/authentik/files/app-litellm.yaml`: provider `litellm-oidc`, client id `litellm`,
redirect `https://litellm.kub.internal/sso/callback`, the `openid email profile` scopes, and a
binding to `authentik Admins`. `GENERIC_ROLE_MAPPINGS_ROLES` in `values.yaml` maps that group to
`proxy_admin`. The client secret is read from Secret `litellm-oidc`/`CLIENTSECRET` in namespace
`litellm`; `authentik-sso` carries the same value as `LITELLM_CLIENT_SECRET` because Secrets do not
cross namespaces. The operator's steps are in
[`docs/runbooks/authentik-apps.md`](../../../../docs/runbooks/authentik-apps.md).

Only the browser surface is affected. `disable_password_login_when_sso_enabled: true` in
`files/config.yaml` refuses `UI_USERNAME`/`UI_PASSWORD` and the master key on the login form;
`AUTO_REDIRECT_UI_LOGIN_TO_SSO=true` sends `/ui/login` straight to `/sso/key/generate` and on to
authentik. `NO_DOCS` and `NO_OPENAPI` turn off the Scalar API reference and `/openapi.json`, and
`ROOT_REDIRECT_URL=/ui/` makes `/` send the browser to the UI (and so to SSO). API clients still
authenticate with bearer keys (master key for the admin API, virtual key for OpenCode) on `/v1/*`,
`/model/*` and `/health/*`; native OIDC puts no redirect on those paths.

The Traefik rule negates `/metrics` and `/openapi.json`, so the LAN hostname answers neither even
though Prometheus needs the metrics. The Prometheus callback in `files/config.yaml` still serves
`/metrics` on port 4000, and Prometheus scrapes the pod directly through the
`kubernetes-pods-slow` job by annotation; the metrics carry hashed key ids and model labels, never a
key value. The readiness endpoint reports PostgreSQL reachability, while liveness asks only whether
the process answers, so a database blip does not restart the gateway.

## Backup

The gateway has no PersistentVolumeClaim: its configuration is this chart and its state is the
`litellm` database on the shared PostgreSQL instance. The nightly `postgres-dump` CronJob enumerates
every database and dumps `litellm` alongside the others, so the existing `postgres-dumps` row in
`cluster/helm/backup/values.yaml` covers it; there is no claim row to add. Restoring it is
[`docs/runbooks/postgres-restore.md`](../../../../docs/runbooks/postgres-restore.md).
