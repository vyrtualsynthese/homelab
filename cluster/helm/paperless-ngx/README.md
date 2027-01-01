# paperless-ngx

The document archive on `nas`: paperless-ngx itself, a Valkey broker, Gotenberg
and Apache Tika for office documents and mail, and an MCP server sidecar in the
paperless pod. The route is native OIDC through authentik (`paperless.kub.internal`),
LAN-only, with the app's own login refusing anyone outside the allowed account.
The MCP endpoint (`paperless-mcp.kub.internal`) is LAN-only and authenticates
each request with the caller's own Paperless API token as a Bearer header.

## What it expects to exist

Secrets in the `paperless` namespace, created by hand and recorded in the
operator's password manager:

| Secret | Key | Read by |
|---|---|---|
| `paperless-secret` | `PAPERLESS_SECRET_KEY` | paperless app (Django secret key, required at start) |
| `paperless-db` | `PAPERLESS_DBPASS` | paperless app |
| `paperless-admin` | `PAPERLESS_ADMIN_PASSWORD` | paperless app (`PAPERLESS_ADMIN_USER=admin`) |
| `paperless-oidc` | `SOCIALACCOUNT_PROVIDERS` | paperless app (django-allauth JSON) |
| `paperless-mcp` | `PAPERLESS_TOKEN` | MCP sidecar (shared indexer/admin token) |

PostgreSQL database `paperless`, role `paperless`, on the shared instance in
`databases`. The `nfs-paperless` StorageClass comes from Application
`nfs-paperless`; the export is `/mnt/storage/nfs/paperless` on `nas`.

## Storage

- `paperless-media` (20Gi, `nfs-paperless`): `/usr/src/paperless/media`, the
  archived documents.
- `paperless-consume` (1Gi, `nfs-paperless`): `/usr/src/paperless/consume`, the
  drop folder; files placed there are ingested and OCRed.
- `paperless-ngx-config` (128Mi, `local-path`): `/usr/src/paperless/data`.

## Contract notes

All objects carry `app.kubernetes.io/name` and `app.kubernetes.io/instance`.
Every container sets memory requests and limits and drops all capabilities.
Paperless runs as uid/gid 1100, matching the NFS export's squashed owner and
`fsGroup`. Liveness asks `/` and readiness asks `/accounts/login/`; the MCP
sidecar has no health path upstream, so both probes are TCP on 3001. Valkey and
Tika also use a TCP liveness and a command readiness.
