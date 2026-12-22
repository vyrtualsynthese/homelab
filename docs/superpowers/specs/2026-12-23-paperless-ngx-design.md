# paperless-ngx for searchable scanned paperwork — design

> **In one line.** A paperless-ngx chart and Application with native authentik SSO restricted to the
> operator, an HTTP MCP sidecar for the operator's LLM, IMAP archiving for two Gmail accounts,
> documents on a new mechanical-disk NFS class, and the archive named as a security-critical dataset.
> **Use it when** implementing or reviewing card #1467 · **Kind:** design · **Card:** #1467

**Sources** `cluster/helm/nfs/provisioner/values/`, `cluster/helm/backup/values.yaml`,
`docs/security/critical-points.md`, `docs/runbooks/authentik-apps.md`,
`docs/runbooks/postgres-add-database.md`, paperless-ngx v3.6.3 docs (`configuration.md`,
`advanced_usage.md`), OrellBuehler/paperless-mcp v1.10.5 README.

## Goal and scope

Scanned paperwork (invoices, contracts, letters) is currently files in folders with no full-text
search. Deploy paperless-ngx so a scan or an email becomes a searchable document, filed by tag and
correspondent.

Operator scope added to card #1467:

- Expose an MCP server for the operator's LLM, with multi-account support and **full** (read/write)
  access.
- Hostnames use only `.kub.internal` for now; the card's `paperless.kub.local` is superseded by
  `paperless.kub.internal`.
- Protected by authentik and available **only** to the operator's account — `vronteix` is the
  authentik user `vyrtualsynthese` (the admin).
- 3-2-1 backup, with paperless rows in the backup matrix carrying measured sizes.
- Documents (~10 GB, pdf/docx/ppt/xls) on a mechanical disk as NFS. "SSH as NFS" is not needed: pods
  mount NFS directly and a scanner can drop into the same export over NFS or ssh on `nas`.
- IMAP archiving for two Gmail accounts; the operator's agent can read the archived mail through the
  MCP server.
- The paperwork is **security-critical** data: it gets a row in `docs/security/critical-points.md`
  and the backup docs name it.

## Decisions

### 1. Chart: local chart (pattern A)

Upstream ships no maintained official Helm chart (only Docker Compose). The community `gabe565`
chart's last release is `0.24.1` from 2025-02-20 and is stale. A local chart at
`cluster/helm/paperless-ngx` owns the Deployment, Services, PVCs and IngressRoutes, following the
contract in `docs/charts/README.md`. One Application object at
`cluster/argocd/projects/paperless/paperless-ngx.yaml`, destination namespace `paperless` with
`CreateNamespace=true`, pinned to `develop`, no `syncPolicy.automated`.

### 2. Workloads

All pods pinned to `nas` (`nodeSelector: kubernetes.io/hostname: nas`), the same node as PostgreSQL
and the NFS export. `strategy: Recreate` on the stateful paperless pod.

- **paperless** — one Deployment, one pod with two containers:
  - `paperless-ngx` `v3.6.3` pinned tag + digest (`ghcr.io/paperless-ngx/paperless-ngx`), port 8000.
    Modern paperless-ngx runs the web server and the task worker in one container.
  - **MCP sidecar** `ghcr.io/orellbuehler/paperless-mcp` `v1.10.5` pinned tag + digest, port 3001,
    `MCP_TRANSPORT=http`, `PORT=3001`, `PAPERLESS_URL=http://127.0.0.1:8000`. No static
    `PAPERLESS_TOKEN`: each client sends its own `Authorization: Bearer <paperless token>` and every
    Paperless call is made with that token. No `PAPERLESS_READ_ONLY` — full access as requested.
    Liveness/readiness on its HTTP endpoint; shared pod network means the sidecar reaches Paperless
    on loopback.
- **redis** — Deployment + Service on 6379, upstream image pinned with digest, `emptyDir` storage
  (queue only; documents live in the consume folder and survive a restart), no persistence.
- **gotenberg** — Deployment + Service on 3000, `gotenberg/gotenberg` pinned tag + digest.
- **tika** — Deployment + Service on 9998, `apache/tika` pinned tag + digest.
- Every container sets memory requests/limits; CPU requests small; images carry Renovate annotations.

`PAPERLESS_TIKA_ENABLED=1`, `PAPERLESS_TIKA_GOTENBERG_ENDPOINT=http://gotenberg:3000`,
`PAPERLESS_TIKA_ENDPOINT=http://tika:9998`, `PAPERLESS_REDIS=redis://redis:6379`,
`PAPERLESS_OCR_LANGUAGE=fra+eng`, `TZ=Europe/Paris`, `PAPERLESS_TIME_ZONE=Europe/Paris`,
`PAPERLESS_URL=https://paperless.kub.internal`, `PAPERLESS_ALLOWED_HOSTS=paperless.kub.internal,localhost`,
`PAPERLESS_CSRF_TRUSTED_ORIGINS=https://paperless.kub.internal`.

### 3. PostgreSQL

The shared instance in `databases`, database and role `paperless` per
`docs/runbooks/postgres-add-database.md`; the namespace is added to
`cluster/helm/platform/network-policy/values/databases.yaml` first. The existing nightly
`postgres-dumps` job enumerates every non-template database, so paperless's database is backed up
without a new row. Chart env: `PAPERLESS_DBHOST=postgres.databases.svc.cluster.local`,
`PAPERLESS_DBPORT=5432`, `PAPERLESS_DBNAME=paperless`, `PAPERLESS_DBUSER=paperless`,
`PAPERLESS_DBPASS` from Secret `paperless-db`.

### 4. Storage: an eighth NFS class on `nas`

- New export `/mnt/storage/nfs/paperless` on the mechanical mergerfs union, declared in
  `ansible/roles/nfs/templates/exports.j2` with the next free `fsid=14` and the standard options
  (`rw,sync,root_squash,no_subtree_check,anonuid=1100,anongid=1100`), directory created by the role's
  file task; the file's header comment counting the exports is updated.
- New provisioner release `nfs-paperless` (`cluster/helm/nfs/provisioner/values/paperless.yaml`,
  Application `cluster/argocd/projects/nfs/nfs-paperless.yaml`), following `nfs-syncthing`.
- Claims: `paperless-media` (20Gi, `nfs-paperless`) at `/usr/src/paperless/media`, `paperless-consume`
  (1Gi, `nfs-paperless`) at `/usr/src/paperless/consume`, `paperless-config` (128Mi, `local-path`) at
  `/usr/src/paperless/data`. The index is rebuildable and stays under the config claim.
- The scanner drops a PDF into `/mnt/storage/nfs/paperless/<consume pvc dir>` on `nas`, or mounts the
  export over NFS. The path is recorded in the chart README.

### 5. Sign-in: native OIDC through authentik, operator only

- Paperless supports django-allauth OIDC: `PAPERLESS_APPS=allauth.socialaccount.providers.openid_connect`
  and `PAPERLESS_SOCIALACCOUNT_PROVIDERS` with one `openid_connect` app (`provider_id:
  authentik`, `name: authentik`, `client_id: paperless`, `secret` from Secret, `server_url:
  https://authentik.kub.home.ashudev.com/application/o/paperless/.well-known/openid-configuration`).
  `PAPERLESS_SOCIAL_AUTO_SIGNUP=true`, `PAPERLESS_DISABLE_REGULAR_LOGIN=true`,
  `PAPERLESS_REDIRECT_LOGIN_TO_SSO=true`.
- First superuser comes from `PAPERLESS_ADMIN_USER` / `PAPERLESS_ADMIN_PASSWORD` (Secret) on first
  start; the operator's SSO identity is linked to or promoted as superuser once, by the operator.
- authentik blueprint `cluster/helm/authentik/files/app-paperless.yaml`: OAuth2 provider
  `paperless-oidc` (confidential, authorization_code + refresh_token, client id `paperless`,
  redirect `https://paperless.kub.internal/accounts/oidc/authentik/login/callback/`), application
  slug `paperless`, and a `policybinding` whose group is a new `paperless-users` group holding only
  `vyrtualsynthese` (defined in `groups.yaml`). Nobody else may sign in.
- Client secret: new key `PAPERLESS_CLIENT_SECRET` in Secret `authentik-sso` (authentik worker env)
  and the same value in Secret `paperless-oidc` (`CLIENTSECRET`) in namespace `paperless`.
- Route: `paperless.kub.internal`, Traefik `IngressRoute` on `websecure`, `tls.options: internal-tls`
  in `kube-system`, middleware `kube-system-lan-only@kubernetescrd` only (no forward-auth — OIDC
  identifies the user), plus the `web` redirect twin to https.

### 6. MCP route and accounts

- Route `paperless-mcp.kub.internal`, `websecure`, `internal-tls`, `lan-only`, **no authentik gate**:
  an MCP client cannot complete an OIDC browser login; the MCP server authenticates every request
  with the client's own Paperless API token. The route exposes port 3001.
- Multi-account: each MCP client sends its own Paperless user's API token; the server performs every
  Paperless call with that token, so each client sees only the documents that account may see.
- The operator issues the API token(s) in the Paperless UI; the LLM's token uses the operator's
  account (full access). A separate read-only Paperless user can be created later if a narrower agent
  needs one; nothing in the chart assumes it.

### 7. Email archiving

Two Gmail accounts are added as Paperless mail accounts in the web UI (Settings → Mail), each with
its own rules and tags. Credentials (Gmail app password or OAuth client) are supplied by the
operator and stored in the application database, not in git. Egress to `imap.gmail.com:993` /
`smtp.gmail.com:587` is allowed in the network policy. The archived mail is searchable through the
web UI and through the MCP server's mail/search tools.

### 8. Backups and "security-critical" classification

The nightly backup already covers all three copies: original on the nas disk, OVH bucket `GRA`,
Scaleway mirror. Additions in `cluster/helm/backup/values.yaml`:

- `nfs.paths` row `{tag: paperless, path: /mnt/storage/nfs/paperless}` — covers media and consume in
  the `nfs` stream (the long-retention stream, 10-year yearly tail). Raise the `nfs` stream
  `budgetGiB` from 40 to fit the measured archive + email, with the measured size in the row's
  comment (measured after deployment; the row still lands in this change).
- `nodes.nas.claims` row `{claim: paperless-config, namespace: paperless, kind: files}` with its
  measured size.
- The PostgreSQL dump of the `paperless` database is already covered by `postgres-dumps`.

Classification and docs:

- `docs/security/critical-points.md`: new row for **the paperless document archive and its database**
  — what stops without it (tax/contract paperwork and archived mail), where the copies are (`nfs`
  stream tag `paperless`, `postgres-dumps` in `nodes-nas` stream, Scaleway mirror), and the recovery
  page.
- `docs/backup/what-a-loss-costs.md`: name the paperless archive in the streams table and in the
  kopia/restore narrative where the nfs stream is listed.
- `docs/how-it-works/storage.md`: add `nfs-paperless` to the class table and turn "one chart, seven
  releases" into eight.
- `docs/backup/coverage.md`: regenerate via `python3 hack/gen_docs.py --write --only coverage`.
- The generated application catalogue is updated by its generator; `docs/secrets.md` gains the
  `paperless` namespace Secrets and the new `authentik-sso` key; `docs/reference/sso-applications.md`
  gains the paperless row.
- `hack/check-all.sh` and the `hack/tests` suite must pass, including `check-exposure.sh`,
  `check-trafik-refs.sh`, `check-chart-contract.sh`, `check-docs.sh`.

### 9. Network policy

New `cluster/helm/platform/network-policy/values/paperless.yaml`: accept Traefik to the paperless pod
on 8000 and 3001; allow paperless pods to reach redis/gotenberg/tika in the same namespace, postgres
in `databases` on 5432, authentik/Traefik LAN address for OIDC discovery and token exchange (443),
DNS, and the internet on 993/587 for IMAP/SMTP. The `databases` policy value gains the `paperless`
namespace as a consumer of postgres.

## Verification

1. A PDF dropped into the consume folder appears in Paperless with OCR text; a word that exists only
   on the scanned page returns it in search.
2. `https://paperless.kub.internal` answers over TLS from inside the LAN; an unauthenticated request
   redirects to authentik; only `vyrtualsynthese` can complete sign-in; `Girldy` is refused.
3. `https://paperless-mcp.kub.internal/mcp` answers an MCP handshake with an `Authorization: Bearer
   <paperless token>` header and refuses a missing/bad token.
4. The two Gmail accounts are configured and a test email archives into a searchable document.
5. `cluster/helm/backup/values.yaml` has both paperless rows with measured sizes; `hack/gen_docs.py`
   coverage output matches; a restore drill reads one document back from the `nfs` stream.
6. `docs/security/critical-points.md` lists the paperless archive.
7. `hack/check-all.sh` passes on the rebased tree; PR opened against `develop`.
