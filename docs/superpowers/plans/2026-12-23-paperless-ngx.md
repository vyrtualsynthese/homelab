# paperless-ngx — implementation plan

> **In one line.** Seven tasks that turn the approved [design](../specs/2026-12-23-paperless-ngx-design.md)
> into a paperless-ngx chart, its route, its storage class, its authentik blueprint, its backup
> rows and the documentation that names the archive security-critical.
> **Use it when** executing card #1467 · **Kind:** plan

**Spec:** [`docs/superpowers/specs/2026-12-23-paperless-ngx-design.md`](../specs/2026-12-23-paperless-ngx-design.md)

## Task 1 — NFS export and class on `nas`

1. `ansible/roles/nfs/templates/exports.j2`: add `/mnt/storage/nfs/paperless` with `fsid=13`
   (the next free value) and the standard options; change the header's "Seven lines" to "Eight".
2. `ansible/roles/nfs/tasks/main.yml`: the read-back asserts `!= 7`; make it `!= 8` and update the
   comments that say seven.
3. `cluster/helm/nfs/provisioner/values/paperless.yaml`: copy `nfs-syncthing.yaml`, name
   `nfs-paperless`, path `/mnt/storage/nfs/paperless`, `volumeName: nfs-paperless`, storage class
   `nfs-paperless`. Update the shared base comment "seven exports" to "eight".
4. `cluster/argocd/projects/nfs/nfs-paperless.yaml` (CRLF): Application `nfs-paperless`, namespace
   `paperless`, `CreateNamespace=true`, path `cluster/helm/nfs/provisioner`, valueFiles
   `values/paperless.yaml`, release `nfs-paperless`.
5. Create the directory `/mnt/storage/nfs/paperless` on `nas` (owner 1100:1100) and apply the
   export table with the repository's Ansible playbook, or leave that operator step named in the PR.

## Task 2 — paperless-ngx chart (`cluster/helm/paperless-ngx`, pattern A)

Files:

- `Chart.yaml`: name `paperless-ngx`, version `0.1.0`, `appVersion: "3.6.3"`.
- `values.yaml`:
  - `paperless.image`: `ghcr.io/paperless-ngx/paperless-ngx` tag
    `3.6.3@sha256:51992fd0d2b070a52c55b389025ee13d80991f05828f3c07b360e15d6a58b517`.
  - `mcp.image`: `ghcr.io/orellbuehler/paperless-mcp` tag
    `1.10.5@sha256:756954c833a24f0c5a5bf738af5bb42411ea7eb4dbc097861fb0c10778a8e832`.
  - `valkey.image`: `docker.io/valkey/valkey` tag
    `9-alpine@sha256:63acba13b60aa26caba528dd1db935fc635607daf043cd49f76162187059784c`.
  - `gotenberg.image`: `docker.io/gotenberg/gotenberg` tag
    `8.38@sha256:aa552cc115db488e0f0bcb07446aac13071ad51505b642c84bb894500907b42b`, command
    `gotenberg --chromium-disable-javascript=true --chromium-allow-list=^file:///tmp/.*`.
  - `tika.image`: `docker.io/apache/tika` tag
    `3.3.1.0@sha256:90b7fa1dc018434075fce9e1d9b88b1e3d0ea6979d0cf86e116c79a8073ae973`.
  - Every image carries a `# renovate: datasource=docker` annotation.
  - `nodeSelector: kubernetes.io/hostname: nas` on every Deployment; paperless Deployment uses
    `strategy: Recreate`.
  - Paperless pod: `runAsUser: 1100`, `runAsGroup: 1100`, `fsGroup: 1100`,
    `runAsNonRoot: true`, `allowPrivilegeEscalation: false`, `capabilities.drop: [ALL]`,
    `seccompProfile: RuntimeDefault`.
  - Inline env: `PAPERLESS_URL=https://paperless.kub.internal`, `PAPERLESS_ALLOWED_HOSTS`,
    `PAPERLESS_CSRF_TRUSTED_ORIGINS`, `PAPERLESS_DBHOST=postgres.databases.svc.cluster.local`,
    `PAPERLESS_DBPORT=5432`, `PAPERLESS_DBNAME=paperless`, `PAPERLESS_DBUSER=paperless`,
    `PAPERLESS_REDIS=redis://paperless-valkey:6379`, `PAPERLESS_TIKA_ENABLED=1`,
    `PAPERLESS_TIKA_ENDPOINT=http://paperless-tika:9998`,
    `PAPERLESS_TIKA_GOTENBERG_ENDPOINT=http://paperless-gotenberg:3000`,
    `PAPERLESS_OCR_LANGUAGE=fra+eng`, `PAPERLESS_TIME_ZONE=Europe/Paris`, `TZ=Europe/Paris`,
    `PAPERLESS_APPS=allauth.socialaccount.providers.openid_connect`,
    `PAPERLESS_SOCIAL_AUTO_SIGNUP=true`, `PAPERLESS_DISABLE_REGULAR_LOGIN=true`,
    `PAPERLESS_REDIRECT_LOGIN_TO_SSO=true`, `PAPERLESS_ADMIN_USER=admin`.
  - Secrets via `extraEnv`: `PAPERLESS_DBPASS` (Secret `paperless-db`, key
    `PAPERLESS_DBPASS`), `PAPERLESS_ADMIN_PASSWORD` (Secret `paperless-admin`, key
    `PAPERLESS_ADMIN_PASSWORD`), `PAPERLESS_SOCIALACCOUNT_PROVIDERS` (Secret
    `paperless-oidc`, key `SOCIALACCOUNT_PROVIDERS`). The OIDC JSON names `provider_id:
    authentik`, `name: authentik`, `client_id: paperless` and the `server_url`
    `https://authentik.kub.home.ashudev.com/application/o/paperless/.well-known/openid-configuration`;
    its `secret` is rendered into the Secret, not the chart.
  - MCP sidecar env: `MCP_TRANSPORT=http`, `PORT=3001`, `PAPERLESS_URL=http://127.0.0.1:8000`,
    `PAPERLESS_API_VERSION=10`, `PAPERLESS_TOKEN` from Secret `paperless-mcp` key
    `PAPERLESS_TOKEN` (required by the server even in HTTP mode as the indexer/admin token; each
    client still sends its own Bearer token per request). Full access: no `PAPERLESS_READ_ONLY`.
  - Probes: paperless liveness `httpGet /` port `http`; readiness `httpGet /accounts/login/` port
    `http` (distinct handlers). MCP liveness/readiness `tcpSocket 3001` (the server exposes only
    `/mcp`, no health endpoint); valkey `tcpSocket 6379`, gotenberg `httpGet /health`, tika
    `tcpSocket 9998`.
  - Resources: paperless requests 100m/512Mi, limits 2Gi (bounded, OCR); mcp 10m/64Mi, limit
    256Mi; valkey 10m/64Mi, limit 192Mi; gotenberg 50m/128Mi, limit 1Gi; tika 50m/256Mi, limit
    1Gi.
  - PVCs: `paperless-media` 20Gi `nfs-paperless`, `paperless-consume` 1Gi `nfs-paperless`,
    `paperless-config` 128Mi `local-path` (named `paperless-config`).
- `templates/_helpers.tpl`: copy the litellm helpers.
- `templates/deployment.yaml`: paperless + MCP sidecar, three mounts, `Recreate`.
- `templates/stateless.yaml`: valkey, gotenberg, tika Deployments + Services, each with
  `app.kubernetes.io/component` selector labels.
- `templates/service.yaml`: paperless Service on 8000 plus a separate Service `paperless-mcp` on
  3001 selecting the same pod by component label? The sidecar shares the pod selector; a
  Service on 3001 named `paperless-mcp` selecting the paperless pod labels is enough.
- `templates/pvc.yaml`: the three claims.
- `templates/ingressroute.yaml`: loop over two routes from values — `paperless.kub.internal` ->
  port 8000 and `paperless-mcp.kub.internal` -> port 3001; `websecure`, `internal-tls` in
  `kube-system`, middleware `lan-only` only, plus a `web` redirect twin for each.
- `README.md`: what the chart runs, the consume path on `nas`, the Secrets it expects, and
  contract notes.
- `cluster/argocd/projects/paperless/paperless-ngx.yaml` (CRLF): Application `paperless-ngx`,
  namespace `paperless`, `CreateNamespace=true`, source `cluster/helm/paperless-ngx`.

## Task 3 — network policy and database access

1. `cluster/helm/platform/network-policy/values/paperless.yaml`:
   - ingress: Traefik to pods labelled `app.kubernetes.io/name: paperless-ngx` on ports 8000
     (component `app`) and 3001 (component `mcp`); nothing else reaches them.
   - egress: paperless app pod to same-namespace valkey (6379), tika (9998), gotenberg (3000);
     to `databases` `app: postgres` 5432; authentik OIDC on `192.168.1.46/32` 443, the Traefik
     svclb and Traefik pod entries mirroring `values/litellm.yaml`; internet 443 and mail on
     993/587 via `cidr: 0.0.0.0/0` with the cluster/LAN `except` lists. MCP needs none beyond
     loopback; valkey/tika/gotenberg deny egress except DNS and, for tika/gotenberg, nothing.
2. `cluster/helm/platform/network-policy/values/databases.yaml`: add
   `- namespace: paperless` with port 5432 to the postgres accept list; add `paperless` to the
   consumer comment list.
3. `cluster/argocd/projects/platform/network-policy-paperless.yaml` (CRLF): mirror
   `network-policy-litellm.yaml` for namespace `paperless`.

## Task 4 — authentik OIDC (operator only)

1. `cluster/helm/authentik/files/groups.yaml`: add `paperless-users` group (not superuser,
   "May open Paperless; the operator's admin account only").
2. `cluster/helm/authentik/files/app-paperless.yaml`: blueprint modelled on `app-vikunja.yaml`:
   OAuth2 provider `paperless-oidc` (confidential, authorization_code + refresh_token, client id
   `paperless`, `client_secret: !Env PAPERLESS_CLIENT_SECRET`, redirect
   `https://paperless.kub.internal/accounts/oidc/authentik/login/callback/`, strict), scope
   mappings openid/email/profile (email verified expression), application slug `paperless`, and
   a policybinding to `paperless-users` only. Also a group membership entry placing
   `vyrtualsynthese` in `paperless-users` (the operator's account; no other user).
3. `cluster/helm/authentik/values.yaml`: add `PAPERLESS_CLIENT_SECRET` from Secret
   `authentik-sso` key `PAPERLESS_CLIENT_SECRET` to the worker env (where `VIKUNJA_CLIENT_SECRET`
   is wired).
4. Operator steps (documented in the PR, not in git): add `PAPERLESS_CLIENT_SECRET` to
   `authentik-sso`; create `paperless-oidc` (CLIENTSECRET and SOCIALACCOUNT_PROVIDERS JSON),
   `paperless-db`, `paperless-admin`, `paperless-mcp` in namespace `paperless`; create the
   `paperless` role/database in PostgreSQL per `docs/runbooks/postgres-add-database.md`.

## Task 5 — backups and the security-critical classification

1. `cluster/helm/backup/values.yaml`: under `nfs.paths` add
   `{tag: paperless, path: /mnt/storage/nfs/paperless}` with the measured size (recorded after
   the first snapshot) and rationale comment (paperwork + archived mail, ten-year retention
   stream); raise the `nfs` stream `budgetGiB` from 40 to 60 with a comment naming the paperless
   archive's ~10 GB baseline plus headroom. Under `nodes.nas.claims` add
   `{claim: paperless-config, namespace: paperless, kind: files}` with its measured size.
2. `docs/security/critical-points.md`: new row **The paperless document archive and its
   database** — what stops (tax/contract paperwork and archived mail, searchable history),
   copies (`nfs` stream tag `paperless`, `postgres-dumps` in `nodes-nas`, Scaleway mirror), and
   recovery page (`../runbooks/restore.md`).
3. `docs/backup/what-a-loss-costs.md`: name the paperless archive in the `nfs` stream row.
4. `docs/how-it-works/storage.md`: add `nfs-paperless` row to the class table and "eight
   releases".
5. Run `python3 hack/gen_docs.py --write --only coverage` and `--only routes`, inspect the diff.

## Task 6 — reference docs

1. `docs/how-it-works/applications.md`: rows for `paperless-ngx` (namespace `paperless`, node
   `nas`, chart A), `nfs-paperless` (namespace `paperless`, node `nfs-provisioner` placement
   `nas`? follow the nfs rows' convention), and `network-policy-paperless` (namespace
   `paperless`, node `—`, chart A).
2. `docs/reference/sso-applications.md`: add Paperless row — native OIDC through authentik,
   `paperless-users` (operator only), `paperless.kub.internal`; MCP note that
   `paperless-mcp.kub.internal` has no gate and authenticates per-account Bearer tokens.
3. `docs/secrets.md`: list `paperless-db`, `paperless-admin`, `paperless-oidc`, `paperless-mcp`
   in namespace `paperless`, and the new `PAPERLESS_CLIENT_SECRET` key of `authentik-sso`.

## Task 7 — checks and handover

1. Rebase onto `origin/develop`.
2. `hack/check-all.sh` passes (especially `check-exposure.sh`, `check-chart-contract.sh`,
   `check-docs.sh`, `check-private-keys.sh`, `check-traefik-refs.sh`, `check-app-version.sh`).
3. `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests`.
4. Commit with Gitmoji prefix, push, open PR against `develop`; note the operator steps
   (Ansible export, Secrets, PostgreSQL database, authentik env key, Gmail mail accounts, API
   tokens) and the post-merge verification (PDF OCR search, TLS, authentik refusal for
   `Girldy`, MCP handshake with Bearer token, backup snapshot size and restore read-back).
