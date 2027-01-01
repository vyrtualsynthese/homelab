# litellm

LiteLLM gateway: one OpenAI-compatible endpoint in front of the model provider accounts, so
OpenCode names a lane and the gateway tries its deployments in order.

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
`litellm-config`, the Deployment `litellm`, and the three hand-made Secrets `litellm`, `litellm-db`
and `litellm-oidc` in namespace `litellm`.

```bash
helm template litellm cluster/helm/llm/litellm --namespace litellm
```

## What the values control

| Value | Purpose | Default |
|---|---|---|
| `image.repository`, `image.tag` | Image, tag and multi-arch digest. | `ghcr.io/berriai/litellm`, `1.115.0@sha256:985c86…` |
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

`files/config.yaml` holds one model group per OpenCode lane. Each group lists its deployments
with `order`: writers go Go, CommandCode, metered DeepSeek, then the lane's Console free twin;
the reader lanes `review`, `deep` and `audit` go CommandCode, Go, metered DeepSeek Pro, then the
free twins; `opus` starts on the OpenCode Console endpoint, the only wallet that serves it on this
account. `summary-paid` is the paid-first compaction lane (Go MiMo Flash, CommandCode MiMo Flash,
metered DeepSeek Flash) with no Console free twin, because that twin caps output at 32k and ends a
large compaction summary at `length`; OpenCode pins its `compaction` and `summary` agents to
`gateway/summary-paid`. Every lane then ends on the two
unlimited free fallbacks, `openai/iceman-contributor-free` (`free-go`, Go) and
`openai/stealth/glyph-cluster:free` (`free-cc`, CommandCode), after the metered hop. `search` and
`title` start on the free Go hop, then Go MiMo Flash, metered DeepSeek Flash, the Console free
twin, and `free-cc`. The Console free twins were demoted behind the metered hop on 2026-12-22
(card #2030): the shared free pool was exhausted and answered `429 FreeUsageLimitError`, so a twin
at `order: 1` cost about two seconds on a dead hop every minute. The metered DeepSeek deployments
(`deepseek/deepseek-flash` and `deepseek/deepseek-v4-pro`) carry `thinking: {type: enabled}` as a
deployment default (card #2028): the DeepSeek adapter replays `reasoning_content` only when
thinking mode is active, and OpenCode's readers send no reasoning effort, so api.deepseek.com
otherwise answers 400 on a multi-turn tool call. A
fallback fires only on an error after every paid and metered hop refused, and free models may
retain prompts. There are no
`router_settings.fallbacks` or
`context_window_fallbacks` lists: `order` and `enable_pre_call_checks` replace them, so a prompt
too large for the 200k free twin skips it before dispatch, and a provider's 429 or quota refusal
moves to the next order. Every deployment carries `model_info.cooldown_time: 60`, which outranks a
provider's `Retry-After` header (the free pool advertises its next reset, up to a day) and the
router's own `cooldown_time`, so a refused hop is skipped for one minute rather than for hours. The
request timeout is 110 seconds (below OpenCode's 120-second chunk limit so a stalled hop fails over
before the client gives up). `opus` declares Anthropic's token prices in `model_info` because the
`openai/` prefix hides `claude-opus-5-6` from LiteLLM's cost map, so its spend rows would otherwise
be zero. It contains no secret: every key is an `os.environ/` reference.
The chart renders it as ConfigMap `litellm-config` and mounts it at `/app/config.yaml` through a
`subPath`. A `subPath` mount does not update in place, so a config change takes effect on the next
pod roll; the Deployment's `checksum/config` annotation makes that roll automatic on the next sync.
Restart the pod after editing the ConfigMap by hand.

There is no wallet-pacing job. The provider accounts cap themselves; LiteLLM only orders the hops
and cools a refused one for a minute. `store_model_in_db` stays on for virtual keys and spend rows,
but the model list above is the source of truth. After this chart first syncs on a database that
still holds the old reader deployments `review`, `deep` and `audit` (created by the retired
workstation seed script), delete those three database rows through the Admin UI or
`DELETE /model/<id>` once; otherwise they load beside the config deployments and double each
reader lane. After a Postgres volume reset, recreate the `opencode` virtual key from
`LITELLM_OPENCODE_KEY` through the Admin UI or `/key/generate`; nothing recreates it automatically.

Three Secrets are expected in namespace `litellm`, created by hand and never committed:

| Secret | Keys | Read by |
|---|---|---|
| `litellm` | `LITELLM_MASTER_KEY`, `OPENCODE_GO_KEY`, `COMMANDCODE_KEY`, `DEEPSEEK_KEY`, `KILO_KEY`, `UI_USERNAME`, `UI_PASSWORD` | the gateway pod's `envFrom`; `UI_USERNAME` and `UI_PASSWORD` stay in the Secret but the password form is rejected while SSO is configured |
| `litellm-db` | `password` | `DATABASE_PASSWORD` through `secretKeyRef` |
| `litellm-oidc` | `CLIENTSECRET` | `GENERIC_CLIENT_SECRET` through `secretKeyRef`; the same value is `LITELLM_CLIENT_SECRET` in `authentik-sso` so the blueprint's `!Env` can read it |

The values are the same ones the workstation `.env` held. `LITELLM_OPENCODE_KEY` is not a
server-side key: it is the virtual key OpenCode presents and lives in the OpenCode environment.
The old `litellm-pace` Secret is no longer read by any workload and can be deleted. The gateway's
database is the `litellm` role and database on the shared PostgreSQL
instance, created before the first sync by [`docs/runbooks/postgres-add-database.md`](../../../../docs/runbooks/postgres-add-database.md)
with `APP=litellm`, `APP_NS=litellm`, `APP_SECRET=litellm-db` and `APP_SECRET_KEY=password`
(whose Step 5 appends the row to the runbook log). The
network policy values file `cluster/helm/platform/network-policy/values/litellm.yaml` and
`values/databases.yaml` carry the two directions of the PostgreSQL allow.

The pod runs with AppArmor `Unconfined` because Ubuntu 26.04's container profile denies a process
signalling its own child: Prisma's `prisma migrate deploy` cannot stop its schema-engine child and
the pod never leaves startup. `postgres` and `flaresolverr` carry the same exception, and card #750
removes it once the host profile is fixed.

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
key value. The callback excludes 19 unread caller/deployment labels and 41 unread families at the
source (`prometheus_exclude_labels` / `prometheus_exclude_metrics`), leaving the 12 families read by
Homelab · LiteLLM and its alerts; `docs/reference/metrics.md` is the list. The readiness endpoint
reports PostgreSQL reachability, while liveness asks only whether the process answers, so a database
blip does not restart the gateway.

## Backup

The gateway has no PersistentVolumeClaim: its configuration is this chart and its state is the
`litellm` database on the shared PostgreSQL instance. The nightly `postgres-dump` CronJob enumerates
every database and dumps `litellm` alongside the others, so the existing `postgres-dumps` row in
`cluster/helm/backup/values.yaml` covers it; there is no claim row to add. Restoring it is
[`docs/runbooks/postgres-restore.md`](../../../../docs/runbooks/postgres-restore.md).
