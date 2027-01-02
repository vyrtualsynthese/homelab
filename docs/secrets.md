# Secrets

> **In one line.** Every Kubernetes Secret the in-repo charts expect to find already in the cluster,
> where it lives, who reads it and where its value comes from — never the value itself — then the
> PostgreSQL instance and the per-application database passwords.
>
> **Use it when** a pod is stuck in `CreateContainerConfigError`, a rebuild needs to know which Secret
> to create first, or a credential is being rotated · **Verified** 2026-12-15 · **Kind:** reference
>
> **Sources** `docs/runbooks/last-resort.md`, `docs/security/critical-points.md`, `cluster/helm/`

**Never a value.** Not a password, not a token, not an encoded substitute for one. Values live in
the cluster and in the operator's password manager, nowhere else. Secrets are not in git and must
not be added to it: `hack/check-private-keys.sh` fails when a tracked file carries a private key —
a PEM or PGP block (lower case included), an RFC 4716 SSH2 block, a PuTTY `.ppk`, or a binary DER
key that opens the file — and the documentation scan in `hack/check-docs.sh` fails a page that
carries a secret value.

State: read from the charts on 2026-11-17; the custody of the three rebuild credentials below was
confirmed with the operator on 2026-11-22 (card #461), and every credential the cluster holds was
read out of it and read back from the vault on 2026-11-23 (cards #474, #477), then again on
2026-11-26 — 52 filed notes against 52 Secrets, 109 key values, every one matched. This file is the
whole inventory: every Secret a chart expects, the Secrets no chart declares, then the PostgreSQL
instance and the per-application database passwords.

## Where the values are held

The cluster holds them; the vault is the copy that outlives it. One Bitwarden secure note per
Kubernetes Secret, in the `Homelab` folder, named `homelab-k8s-<namespace>-<name>`: the fields are
the Secret's keys verbatim, and a value too long for one field (the server caps an encrypted field
at 5,000 characters) is split into `<key>.partNN` fields to concatenate in order. Read them back and
compare by hash, never by eye. The notes were taken from the live cluster with the admin kubeconfig
and re-read on 2026-11-26 — 52 Secrets, 109 key values, every one matched on read-back. The eight
notes that covered the Secrets deleted on 2026-11-23 were purged from the vault's trash on
2026-11-26.

- `homelab-backup-last-resort`, id `37b7e624-1994-4b2e-87e0-b50a0016273f` — the restic password, the
  backup bucket's S3 pair and the K3s server token, as the hidden fields `RESTIC_PASSWORD`,
  `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` and `K3S_SERVER_TOKEN`. Losing these loses the backups,
  not just their configuration. Cite it by id, not by name: the name is also written in the notes of
  `homelab-env` and `homelab-keys-env`, so a lookup by name answers more than one item; and it is a
  secure note, so `bw get password` has nothing to return. The read is in
  [`last-resort.md`](runbooks/last-resort.md) Step 1.
- `homelab-env`, `homelab-keys-env`, `homelab-ovh-state-backend` — the API tokens and shell
  credentials from the two files in `~/.config/secrets`, and the OpenTofu state backend pair. The
  edge Pis' `PIHOLE_RBP0_API_KEY` and `PIHOLE_RBP1_API_KEY` — app passwords that
  `hack/check_pihole_parity.py` reads both panels with — and the one `PIHOLE_PANEL_PASSWORD` both
  hosts share, are in `homelab.env`. The panel password is not a Kubernetes Secret and is not set from
  the cluster: `hosts-pi.sh` renders every other Pi-hole setting, and the password alone is written to
  each host's `pihole.env` as `FTLCONF_webserver_api_password`. The two app passwords are also what
  the `pihole-exporter` Secret in `monitoring` carries, under the keys `rbp0` and `rbp1`: the exporter
  reads both panels as well, and it needs one password per host because the two Pis mint different
  ones.
- The edge Pis' sync key pair is operator-supplied and never written by `hosts-pi.sh`: the standby
  holds `/etc/wg-sync/id_ed25519` (`0600 root:root`, the key the minute sync dials with) and the
  authority holds `/var/lib/wg-sync/.ssh/authorized_keys` (`0600 wg-sync:wg-sync`, one line carrying
  `restrict`, `from="192.168.1.38"` and a forced `cat` of the snapshot). Losing either half stops the
  standby's copy; `hosts-pi.sh backup` copies both, so a reflash restores them. Nothing on those hosts
  goes through authentik, and the panel signs in with its own account held in `config/wg-easy.db`
  ([the record](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-26-edge-pis-local-auth-only.md)). The two TLS leaves sit in
  `certs/`, minted with `hack/internal-cert.sh --host <name>`: `tls.pem` and `tls-key.pem` for Caddy
  on 8443, and `pihole.pem` — certificate and key in one file — for Pi-hole's own panel on 443, minted
  with `--alt pi.hole` as well so FTL's default `webserver.domain` matches the leaf.
- `local-ca-key.pem` — the internal CA's private key, so a rebuild can reissue the `*.kub.internal`
  leaf. `homelab-k8s-kube-system-local-cert` — the leaf and key Traefik actually serves, which is the
  pair the copies in `~/.config/secrets/kub-local/` are refreshed from, never the other way round.

Not filed on purpose: the `sh.helm.release.v1.*` release history, service-account tokens, the
k3s-generated node passwords and serving certificate (all regenerable), `dashy-conf`, which is
rendered from `cluster/helm/dashy/files/conf.yml` in git, `authentik`, which is the chart's plain
environment file whose 20 keys hold no credential, and `argocd-notifications-secret`, which holds no
keys at all.

## Application secrets expected by the charts

> Compiled from the charts on 2026-11-17; not verified against the cluster, because the read-only
> account cannot read Secrets. The chart that mounts or references a Secret is the authority on its
> keys.

| Secret | Namespace | Keys and consumer |
|---|---|---|
| `sonarr`, `sonarr-anime`, `radarr`, `radarr-anime`, `lidarr`, `prowlarr` | `media-stack` | `secret` → exportarr APIKEY, and unpackerr's per-instance API key |
| `bazarr`, `bazarr-anime` | `media-stack` | `secret` → exportarr APIKEY (only when `exportarr.enabled`; off until exportarr v3) |
| `autobrr-oidc` | `media-stack` | `client-secret` → `AUTOBRR__OIDC_CLIENT_SECRET`, the authentik provider's client secret |
| `crowdsec-bouncer-key` | `security`, `kube-system` | `api-key` → `BOUNCER_KEY_firewall` on the LAPI, which registers the host bouncer's key at start-up; the same value is the `CROWDSEC_BOUNCER_KEY` line of `~/.config/secrets/homelab.env`, which `ansible/roles/crowdsec` reads, and it reaches `/etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml` on `streaming`. `traefik` → `BOUNCER_KEY_traefik` on the LAPI, and the same value in the `kube-system` copy, which the Traefik pod mounts as `/etc/crowdsec/traefik-bouncer-key` for the `crowdsec` plugin. The two namespaces hold the same key because a Secret does not cross namespaces |
| `crowdsec-lapi-secrets` | `security` | `csLapiSecret` → `CS_LAPI_SECRET` and `registrationToken` → `REGISTRATION_TOKEN`, on both the LAPI and the agent. Made by hand and read through the chart's `secrets.externalSecret.name`: the chart mints neither, because it can only mint them with `lookup`, which ArgoCD cannot answer |
| `security-exporter-authentik` | `security` | `token` → `AUTHENTIK_TOKEN`, a read-only authentik token for the events endpoint that feeds the sign-in counts; `address-salt` → `AUTHENTIK_ADDRESS_SALT`, the salt that turns an address into the `source` label of `homelab_authentik_signins_15m_by_source` (`openssl rand -hex 32`). Both references are `optional`: no token means posture only, no salt means no per-source family |
| `security-exporter-crowdsec` | `security` | `machine-password` → `CROWDSEC_MACHINE_PASSWORD`, the password of the LAPI machine `security-exporter`, created by hand with `cscli machines add`. A machine rather than a bouncer key because `/v1/allowlists` is a watcher endpoint; the exporter reads the active CAPI decisions and the `homelab-lan` size with it. `optional`: no password means no CAPI family, never two zeros |
| `freshrss-oidc` | `news` | `client-secret` → `OIDC_CLIENT_SECRET`, the authentik provider's client secret; `client-crypto-key` → `OIDC_CLIENT_CRYPTO_KEY`, the module's own encryption key |
| `plex` | `media-stack` | `plex_claim` |
| `qbittorrent-exporter` | `media-stack` | `username`, `password` |
| `cross-seed` | `media-stack` | mounted as a file (`conf.secretName`) |
| `recyclarr` | `media-stack` | mounted as a file |
| `recyclarr-api-key` | `media-stack` | `api-key` → `RECYCLARR_API_KEY_FILE`; 32+ characters, created by hand, required by the v9 server (`openssl rand -hex 32`) |
| `filebrowser-oidc` | `filebrowser` | `CLIENTSECRET` → `FILEBROWSER_OIDC_CLIENT_SECRET`, the authentik OAuth2 provider's client secret |
| `vikunja-oidc` | `vikunja` | `CLIENTSECRET` → `VIKUNJA_AUTH_OPENID_PROVIDERS_AUTHENTIK_CLIENTSECRET`, the authentik OAuth2 provider's client secret; the same value is `VIKUNJA_CLIENT_SECRET` in `authentik-sso` |
| `litellm-oidc` | `litellm` | `CLIENTSECRET` → `GENERIC_CLIENT_SECRET`, the authentik OAuth2 provider's client secret; the same value is `LITELLM_CLIENT_SECRET` in `authentik-sso` |
| `koillection` | `koillection` | `APP_SECRET`, `JWT_PASSPHRASE`, `DB_NAME`, `DB_HOST`, `DB_USER`, `DB_PASSWORD` |
| `authentik-env` | `authentik` | `envFrom` |
| `dashy-conf` | `dashy` | rendered by `cluster/helm/dashy/templates/secret-config.yaml` from `files/conf.yml`; holds no credentials |
| `postgres-secrets` | `databases` | Bitnami PostgreSQL `existingSecret` |
| `pgadmin` | `databases` | external chart `existingSecret` |
| `renovate` | `renovate` | external chart `existingSecret` |
| `pihole-exporter` | `monitoring` | `rbp0`, `rbp1` — one Pi-hole app password per edge Pi, mounted as files; the keys are the file names and the order follows `PIHOLE_HOSTNAME` |
| `mktxp-conf` | `monitoring` | mounted as a file |
| `grafana` | `monitoring` | `admin-user`, `admin-password` — required; the chart reads it via `admin.existingSecret` |
| `prometheus-basicauth` | `monitoring` | `web-config.yml` → `--web.config.file` (bcrypt users `ops`, `grafana`, `reload`); `grafana-password` → `PROMETHEUS_GRAFANA_PASSWORD` in Grafana's pod; `reload-password` → `PROMETHEUS_RELOAD_PASSWORD` in the config-reloader's |
| `alert-relay` | `monitoring` | `TOKEN` → `VIKUNJA_TOKEN`, `bot-alertmanager`'s board token; `RELAY_TOKEN` → `RELAY_TOKEN`, the bearer token Grafana presents on `POST /alert` (the same value sits in the `vikunja-alerts` contact point's secure field); both hand-made, and a missing one is `CreateContainerConfigError` |
| `local-cert` | `kube-system` | Traefik default TLS cert (`TLSStore`) |
| `traefik-dashboard` | `kube-system` | `users` — the htpasswd line(s) for the dashboard's basic auth |
| `traefik-ovh` | `kube-system` | `OVH_ENDPOINT`, `OVH_CLIENT_ID`, `OVH_CLIENT_SECRET` → `envFrom` on the Traefik pod; the OAuth2 service account `traefik` is granted the DNS zones `ashudev.com` and `ashuvidz.com` by its IAM policy |
| `litellm` | `litellm` | `LITELLM_MASTER_KEY`, `OPENCODE_GO_KEY`, `COMMANDCODE_KEY`, `DEEPSEEK_KEY`, `KILO_KEY`, `UI_USERNAME`, `UI_PASSWORD` → `envFrom` on the gateway pod; `config.yaml` reads the provider and master keys through `os.environ/`. `UI_USERNAME`/`UI_PASSWORD` stay in the Secret but the local password form is rejected while SSO is configured. Copied by hand from the workstation gateway's `.env` when the gateway moved into the cluster; never committed |
| `litellm-oidc` | `litellm` | `CLIENTSECRET` → `GENERIC_CLIENT_SECRET`, the authentik OAuth2 provider's client secret; the same value is `LITELLM_CLIENT_SECRET` in `authentik-sso`. Created by [`runbooks/authentik-apps.md`](runbooks/authentik-apps.md#litellm-oidc-generic-provider) with `openssl rand -hex 24`; never committed |
| `n8n` | `n8n` | `encryption-key` → `N8N_ENCRYPTION_KEY`, the key n8n encrypts stored credentials with |
| `backup-restic` | `backup` | `RESTIC_PASSWORD`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` (restic's names for any S3 store's pair; the values are OVH's) → `envFrom` in every job of `cluster/helm/backup` |
| `backup-mirror` | `backup` | `MIRROR_PASSWORD`, `SCW_ACCESS_KEY_ID`, `SCW_SECRET_ACCESS_KEY` (the second copy at Scaleway) → read by the `backup-copy` and `backup-prune` jobs alone; it is a separate Secret because every job on every node reads `backup-restic`, and a key that writes the mirror has no business there |
| `k3s-etcd-snapshot-s3-config` | `kube-system` | type `etcd.k3s.cattle.io/s3-config-secret`; `etcd-s3-access-key`, `etcd-s3-secret-key`, `etcd-s3-endpoint`, `etcd-s3-region`, `etcd-s3-bucket`, `etcd-s3-folder`, `etcd-s3-retention`, `etcd-s3-skip-ssl-verify` → read by K3s itself on every snapshot, named by `etcd-s3-config-secret` in `/etc/rancher/k3s/config.yaml` |

- **`traefik-dashboard` is keyed `users`, and the key name is the whole contract.** The Middleware
  [`traefik-dashboard`](../cluster/infrastructure/traefik/dashboard/auth.yaml) reads this Secret, and
  Traefik only looks for `users`, holding `user:hash` lines in htpasswd format (bcrypt preferred). A
  Secret that carries its hash under any other key — `auth` was the mistake, live from 2023 to
  2026-11-22 — gives a middleware with **no users**, which answers `401` to every request, correct
  password included. That looks like a working password prompt, which is why it survived so long.
  Recreate it and prove it in one sitting. The proof passes
  `--cacert ~/.config/secrets/kub-local/local-ca.pem`, because `traefik.kub.internal` is served by the
  cluster's internal CA; `-k` would accept whatever answered and hand it the password:

```bash
htpasswd -nbB vronteix '<password>' \
  | kubectl -n kube-system create secret generic traefik-dashboard \
      --from-file=users=/dev/stdin --dry-run=client -o yaml | kubectl apply -f -
curl -s --cacert ~/.config/secrets/kub-local/local-ca.pem \
  -o /dev/null -w '%{http_code}\n' -u 'vronteix:<password>' \
  --resolve traefik.kub.internal:443:192.168.1.46 https://traefik.kub.internal/dashboard/   # 200
```

- **`prometheus-basicauth` is a hash per user plus a plaintext copy for the machine callers.** The
  file is the contract, as it is for `traefik-dashboard`: Prometheus loads `web-config.yml` as
  `--web.config.file` and answers `401` to anyone it does not name
  (`cluster/helm/monitoring/prometheus/values.yaml`). `grafana-password` and `reload-password` exist
  because those callers cannot sign in with a hash: Grafana provisions a datasource with one, and
  `reload-password` reaches two readers — the config-reloader, through the environment the kubelet
  pastes into `--reload-url`, and Prometheus's own self-scrape, through
  `password_file: /etc/prometheus-web-config/reload-password`. That is why it must stay URL-safe.
  The Secret must exist **before** a sync mounts it — the volume has no `optional` — and the `ops`
  password belongs in `~/.config/secrets/homelab.env` as `PROMETHEUS_AUTH_PASSWORD`:

The three passwords are not echoed while typed, so a silent shell is waiting for them, not stuck, and
`htpasswd` is not assumed: the hash comes from `python3`'s `bcrypt`, which is installed where the
recipe is run from. A rotation needs both pods restarted afterwards — the mounted file updates in
place, but Prometheus reads the web config once, at startup, and Grafana reads the environment the
same way:

```bash
printf 'ops password: ';     read -rs OPS;     echo
printf 'grafana password: '; read -rs GRAFANA; echo
printf 'reload password (letters and digits only): '; read -rs RELOAD; echo
python3 - "$OPS" "$GRAFANA" "$RELOAD" <<'EOF' | kubectl -n monitoring apply -f -
import base64, bcrypt, sys
cfg = "basic_auth_users:\n" + "".join(
    f"  {u}: {bcrypt.hashpw(p.encode(), bcrypt.gensalt()).decode()}\n"
    for u, p in zip(["ops", "grafana", "reload"], sys.argv[1:4]))
print("apiVersion: v1\nkind: Secret\nmetadata:\n  name: prometheus-basicauth\n  namespace: monitoring\ntype: Opaque\ndata:")
for k, v in {"web-config.yml": cfg,
             "grafana-password": sys.argv[2],
             "reload-password": sys.argv[3]}.items():
    print(f"  {k}: {base64.b64encode(v.encode()).decode()}")
EOF
curl -s -o /dev/null -w '%{http_code}\n' --cacert ~/.config/secrets/kub-local/local-ca.pem \
  https://prometheus.kub.internal/-/healthy        # 401
curl -s -o /dev/null -w '%{http_code}\n' -u "ops:$OPS" --cacert ~/.config/secrets/kub-local/local-ca.pem \
  https://prometheus.kub.internal/-/healthy                                              # 200
```

`traefik-ovh` holds the OVH OAuth2 service account the DNS-01 resolver uses. The account `traefik`
uses the client credentials flow, and its IAM policy grants the DNS zones `ashudev.com` and
`ashuvidz.com` only, so a copy of it cannot read another zone, the cloud project, the account or the
billing records. The client id and secret are kept in `~/.config/secrets/homelab.env` outside git as
`OVH_TRAEFIK_CLIENT_ID` and `OVH_TRAEFIK_CLIENT_SECRET`, beside `OVH_TRAEFIK_ENDPOINT`. Rotating it
is a new service account and IAM policy, a Secret update and a pod restart.

`n8n` is an application Secret that must exist **before** its first sync: the deployment reads
`encryption-key` without `optional`, so a missing Secret is `CreateContainerConfigError`, not a pod
that regenerates the key and silently makes every stored credential unreadable. Generate it once with
`openssl rand -hex 32` and keep it in the password manager; changing it later costs the credentials.

`crowdsec-lapi-secrets` has to exist before the first sync too, and for a different reason: the chart
used to mint it, and the way it did that cannot work under ArgoCD. It generates the two values with
Helm's random functions and keeps the live ones through `lookup`, which asks the cluster what is
already there — and ArgoCD renders the chart without a cluster connection, so `lookup` answered
nothing on every refresh. Each comparison produced new values, the Application stayed `OutOfSync` on
the Secret and on the LAPI Deployment, and each sync rewrote both secrets; the agents answered `401`
until they signed in again (card #875). The chart now renders no Secret at all and
reads `csLapiSecret` and `registrationToken` from this one, so a rebuild creates it before the sync
that needs it:

```bash
kubectl -n security create secret generic crowdsec-lapi-secrets \
  --from-literal=csLapiSecret="$(openssl rand -base64 48)" \
  --from-literal=registrationToken="$(openssl rand -hex 24)"
```

The Secret already in the cluster was created by the chart, so it carries ArgoCD's tracking
annotation and would be reported as a resource to prune once git stops describing it. Detach it once;
its data is untouched, and from then on it is the operator's like `crowdsec-bouncer-key`:

```bash
# the trailing dash is what removes the key
kubectl -n security annotate secret crowdsec-lapi-secrets argocd.argoproj.io/tracking-id-
```

### The bouncer keys

`security/crowdsec-bouncer-key` holds both keys the LAPI registers from its environment:
`api-key` as the bouncer `firewall` (the host service on `streaming`, whose copy is the
`CROWDSEC_BOUNCER_KEY` line of `~/.config/secrets/homelab.env`), and `traefik` as the bouncer
`traefik`. The second one is what the `crowdsec` Traefik plugin presents to AppSec, and AppSec
validates it against the LAPI. One value, two namespaces: `traefik` in the existing
`security/crowdsec-bouncer-key`, and a copy in `kube-system` that the Traefik pod mounts as
`/etc/crowdsec/traefik-bouncer-key`. Generate it once and write both before the sync that needs them;
a missing `kube-system` Secret is a Traefik pod stuck at container-create, and a missing `security`
key is a plugin whose every request AppSec answers `401`:

```bash
TRAEFIK_KEY="$(openssl rand -hex 32)"
kubectl -n security patch secret crowdsec-bouncer-key --type merge \
  -p "$(printf '{"data":{"traefik":"%s"}}' "$(printf %s "$TRAEFIK_KEY" | openssl base64 -A)")"
kubectl -n kube-system create secret generic crowdsec-bouncer-key \
  --from-literal=traefik="$TRAEFIK_KEY"
```

Rotating either key is not just writing the new value — the old registration has to go first. The
procedure, for both keys: [`runbooks/crowdsec.md#rotate-a-bouncer-key`](runbooks/crowdsec.md#rotate-a-bouncer-key).

## The restic repositories (`backup` namespace)

`backup-restic` is created by hand, once, before the first backup job runs:

```bash
kubectl -n backup create secret generic backup-restic \
  --from-literal=RESTIC_PASSWORD='<value>' \
  --from-literal=AWS_ACCESS_KEY_ID='<value>' \
  --from-literal=AWS_SECRET_ACCESS_KEY='<value>'

kubectl -n backup create secret generic backup-mirror \
  --from-literal=MIRROR_PASSWORD='<value>' \
  --from-literal=SCW_ACCESS_KEY_ID='<value>' \
  --from-literal=SCW_SECRET_ACCESS_KEY='<value>'
```

`AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` are the variable names restic's S3 backend reads;
the credentials behind them are the OVH S3 user declared in `infra-main/ovh/backup.tf`, scoped to
`arn:aws:s3:::ashudev-homelab-backup` and nothing else. Read them with `tofu output -raw
access_key_id` and `-raw secret_access_key` in that stack. They are not the state backend's pair and
must never be: that one reaches the OpenTofu state. The restic password is not an S3 credential at
all — it encrypts the repository, and losing it loses the backups.

`backup-mirror` holds the **second copy's** three keys, and only `backup-copy` and `backup-prune`
read it. It is a Secret of its own on purpose: `backup-restic` is `envFrom` on every backup job on
every node, and those containers read application data and NFS exports — a key that writes the
mirror does not belong in them.

- `MIRROR_PASSWORD` encrypts the four mirror repositories at Scaleway. It is deliberately a
  different password from `RESTIC_PASSWORD`: `restic copy` re-encrypts as it writes, so a stolen OVH
  password or key cannot open the copy. It is generated once and stored in the Bitwarden note
  `scaleway-homelab-backup` (folder Homelab), beside the note that holds the primary's.
- `SCW_ACCESS_KEY_ID` and `SCW_SECRET_ACCESS_KEY` are the Scaleway IAM key for the backup writer,
  from the same note. Scaleway keys are **per project**, not per bucket: this one reaches every
  bucket in the backup project, whose only bucket is `ashudev-homelab-backup-2`, and it is separate
  from the key `infra-main`'s CI holds for the same project.
- `MIRROR_PASSWORD` is passed to `restic copy` as the destination's password; the primary's is
  mounted as a file and read with `--from-password-file`, because restic 0.19 reads no
  `RESTIC_FROM_PASSWORD` for `copy`.

The bucket, its versioning and the 30-day noncurrent expiry are declared in
`infra-main/infra-main/scaleway/backup.tf`; the one-time repository creation is
[`runbooks/backup-mirror.md`](runbooks/backup-mirror.md).

### The edge Pis' credential

Each Pi holds `/etc/restic/edge.env`, root-owned and mode 0600, with four lines:
`RESTIC_REPOSITORY` (its own `edge-rbp0` or `edge-rbp1` prefix), `RESTIC_PASSWORD` (the bucket's, the
same value as `backup-restic`), and `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`. It is not a
Kubernetes Secret, because the host writes to the bucket when the cluster is unreachable — the case
the backup exists for.

The S3 pair is a **second OVH user**, declared in `infra-main/ovh/backup.tf` beside the cluster's and
scoped to `ashudev-homelab-backup/edge-rbp0/*` and `.../edge-rbp1/*`. A compromised Pi cannot read or
delete the cluster's streams, and the cluster's own user keeps read on the two prefixes, which is how
`backup-verify` checks them. `hosts-pi.sh setup` never writes this file, and it retires the revoked
`RESTIC_*`/`AWS_*` lines the old 04:00 cron left in `/etc/environment`; see
[`how-it-works/backups.md`](how-it-works/backups.md). `stream` and `prune` refuse a file that is not
exactly those four `KEY=value` lines, naming the file and counting what they found, and `verify`
reports the same: a command whose error output landed in the file used to be sourced line by line,
which surfaced as `│: not found` and then as an S3 signature error.

Each file is stored verbatim as a Bitwarden secure note (`edge-rbp0.env`, `edge-rbp1.env`), because
what a reflashed Pi needs before its first timer run is exactly those four lines. The password inside
is the `homelab-backup-last-resort` item's.

The human account's sudo password is the other edge credential outside this tree: one vault entry per
host, `sudo rbp0` and `sudo rbp1`, 28 characters each and different per host. `hosts-pi.sh` never
writes it and the runbook's `user-data` locks the account (`lock_passwd: true`), because the boot
partition is plain FAT; it is set by hand after a reflash, and step 6 of
[`runbooks/pi-reflash.md`](runbooks/pi-reflash.md) is where, because that is the point when `sudo`
starts asking for it. `hosts-pi.sh verify` names a locked account from that step on. Card #1588 is
the repair that found both Pis locked since the 2026-07-27 reflash.

Three credentials are **not** Kubernetes Secrets, and a rebuild needs all three; the fourth row is the
one Secret K3s reads from outside a chart.

| Credential | Why losing it matters | Where it is kept | Failure domain |
|---|---|---|---|
| the restic repository password | every repository is ciphertext under it; without it the bucket is noise, not a backup | Bitwarden, item `homelab-backup-last-resort`, id `37b7e624-1994-4b2e-87e0-b50a0016273f` (Homelab folder, master-password re-prompt on), written 2026-11-22 | cloud vault |
| the **mirror** repository password (`MIRROR_PASSWORD`) | the four Scaleway copies are ciphertext under it; without it the second copy is noise, and the primary's password does not open it | Bitwarden, item `scaleway-homelab-backup` (Homelab folder), with the Scaleway key pair | cloud vault |
| the OVH S3 pair for the bucket | the bucket cannot be opened, though its contents are intact. The cluster's copy is the `backup-restic` Secret, which dies with the cluster | the same vault item, and derivable: `tofu output -raw access_key_id` in `infra-main/infra-main/ovh` reprints it from the OVH API key | cloud vault, and re-derivable |
| the K3s server join token (`/var/lib/rancher/k3s/server/token`) | an etcd snapshot is encrypted with a key derived from it, so restoring onto a rebuilt host with a different token produces an unreadable snapshot | the same vault item, field `K3S_SERVER_TOKEN` | cloud vault |
| the `k3s-etcd-snapshot-s3-config` Secret's keys | the servers stop uploading their etcd snapshots; they keep running and keep taking local ones, so nothing looks broken until a restore is needed | its own note, `homelab-k8s-kube-system-k3s-etcd-snapshot-s3-config`, with all eight keys — the pair is the bucket's own, no second grant | cloud vault |

### The etcd upload's Secret (`kube-system`)

K3s reads the S3 settings from a Secret of its own type, so the access key never lands on a node's
filesystem. The keys are the flag names, because that is how K3s parses them; a Secret keyed
`access-key` or `secret-key` is ignored and the upload never starts. All eight keys are filed as
`homelab-k8s-kube-system-k3s-etcd-snapshot-s3-config` in the `Homelab` folder.

```bash
kubectl -n kube-system create secret generic k3s-etcd-snapshot-s3-config \
  --type=etcd.k3s.cattle.io/s3-config-secret \
  --from-literal=etcd-s3-access-key='<value>' \
  --from-literal=etcd-s3-secret-key='<value>' \
  --from-literal=etcd-s3-endpoint=s3.gra.io.cloud.ovh.net \
  --from-literal=etcd-s3-region=gra \
  --from-literal=etcd-s3-bucket=ashudev-homelab-backup \
  --from-literal=etcd-s3-folder=etcd \
  --from-literal=etcd-s3-retention=180 \
  --from-literal=etcd-s3-skip-ssl-verify=false
```

`/etc/rancher/k3s/config.yaml` then carries only `etcd-s3: true` and `etcd-s3-config-secret`, whose
value is the Secret's name; **any** other `etcd-s3-*` option in that file
makes K3s ignore the Secret and log a warning, because the Secret is read only when the rest of the
S3 configuration is left at its defaults. The pair is the same OVH user the bucket uses, declared in
`infra-main/ovh/backup.tf`; the endpoints, prefix and retention are in the Secret rather than on the
node for the same reason.

**Every row above shares one failure domain.** Until 2026-11-22 Bitwarden held neither the
repository password nor a K3s token, and the note that read like one ("Kluster Backup codes") is the
retired AWS and syncthing setup whose passwords open nothing. The Bitwarden master password and its
2FA recovery codes are the root of the chain: they are printed on paper and kept offline, and that
page is the only copy (2026-11-22, card #461), so the whole table above is one page away from being
unreachable. The mirror at Scaleway (card #536) outlives the OVH account but not the vault — its
password is in the same item store — so nothing here survives losing Bitwarden.

The procedure that consumes these, with the cluster assumed gone, is
[`runbooks/last-resort.md`](runbooks/last-resort.md).

## The PostgreSQL instance (`databases` namespace)

| Secret | Namespace | Keys | Consumer | Where the value comes from |
|---|---|---|---|---|
| `postgres-superuser` | `databases` | `postgres-password` | The `postgres` container (`POSTGRES_PASSWORD`) and `Job/postgres-bootstrap`; pgAdmin only when the operator types it into the connection prompt by hand | Generated once with `openssl rand -hex 24` before the first sync and kept in the operator's password manager. It initialises `PGDATA`: changing it later does nothing until the role password is changed with `ALTER ROLE`. It is never mounted into pgAdmin, and the pre-registered admin server entry is configured to prompt for it rather than save it. |
| `pg-backup` | `databases` | `backup-password` | `Job/postgres-bootstrap` (sets the role's password) and `CronJob/postgres-dump` (dumps as that role) | Generated at the same time as the superuser password, with the same command. No human types it again; it is pasted from the password manager if the Secret has to be recreated. |
| `pg-exporter` | `databases` | `exporter-password` | The `exporter` sidecar of the `postgres` StatefulSet, through `DATA_SOURCE_PASS` | Generated at the same time, same command. It authenticates `postgres_exporter` over TCP for Prometheus only. |
| `pgadmin` | `databases` | `password` | pgAdmin's own web login (`pgadmin.existingSecret` in the wrapper chart) | Chosen by the operator when the wrapper chart is first synced. The login email is **not** a secret: it is `pgadmin.env.email` in `cluster/helm/databases/pgadmin/values.yaml`. |

`pgadmin-config` is not a Secret but it holds secrets: pgAdmin encrypts the database passwords it
is told to save, and `serverDefinitions` in the wrapper chart pre-registers a server entry
("postgres (read-only)") that logs in as `backup`, whose password the operator may save. The claim
therefore contains encrypted copies of database credentials, and the W4 backup of the `nuc0` config
volumes inherits them. Treat that claim as sensitive even though nothing in it looks like a
password.

All four must exist before ArgoCD syncs the `databases` Applications for the first time. Creating
them is one command each, with the value read from the password manager, for example:

```bash
kubectl -n databases create secret generic postgres-superuser \
  --from-literal=postgres-password='<value>'
```

The key names are not decoration: every consumer above refers to them by name, and a Secret with
the right name and a different key still fails to start its pod.

## Application databases, created on demand

Until the board (2026-11-15) there was no application database, and none is created in advance. Each
one is created when its application is rebuilt, by
[`runbooks/postgres-add-database.md`](runbooks/postgres-add-database.md), which also records the
date and the application in that runbook's log. The `vikunja-db` row at the end of the table below is
the first one created that way.

A Kubernetes Secret belongs to one namespace, so a database password necessarily exists twice: once
beside the instance that creates the role, once beside the application that consumes it.

| Secret | Namespace | Keys it must hold | Consumer | Where the value comes from |
|---|---|---|---|---|
| `pg-<app>` | `databases` | `password` | Whoever runs `ALTER ROLE` or inspects the database; the role itself already holds a hash of it | Generated by the runbook with `openssl rand -hex 24` and copied into the application's Secret below, so both hold the same value. |
| `authentik-env` | `authentik` | `AUTHENTIK_SECRET_KEY`, `AUTHENTIK_BOOTSTRAP_PASSWORD`, `AUTHENTIK_POSTGRESQL__PASSWORD`, `AUTHENTIK_POSTGRESQL__HOST`, plus the SMTP password when email is enabled. Every key is exported into the container with `envFrom` | authentik server and worker | Generated by the database runbook and the phase 1 rebuild. The bootstrap password creates `akadmin` on first start only; change it in the UI after the first login. The secret key signs sessions and cookies. |
| `authentik-sso` | `authentik` | `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`, `PLEX_TOKEN`, `GRAFANA_CLIENT_SECRET`, `PGADMIN_CLIENT_SECRET`, `KAVITA_CLIENT_SECRET`, `ARGOCD_CLIENT_SECRET`, `CALIBRE_CLIENT_SECRET`, `RADARR_CLIENT_SECRET`, `RADARR_ANIME_CLIENT_SECRET`, `FRESHRSS_CLIENT_SECRET`, `FILEBROWSER_CLIENT_SECRET`, `VIKUNJA_CLIENT_SECRET`, `AUTOBRR_CLIENT_SECRET`, `LITELLM_CLIENT_SECRET`, `PAPERLESS_CLIENT_SECRET`. Exported into the authentik server and worker with `envFrom`; the blueprint `!Env` tags read it | authentik server and worker | Source and provider client secrets, created by the operator. The same values are copied into each application's own Secret (`grafana-oidc`, `pgadmin-oidc`, `freshrss-oidc`, `filebrowser-oidc`, `vikunja-oidc`, `litellm-oidc`, `autobrr-oidc`, `paperless-oidc`), or its UI (`calibre`, pasted into Calibre-Web's OAuth settings because it stores it in `app.db`), because Secrets do not cross namespaces. There is no `WG_EASY_CLIENT_SECRET`: no `wg-easy` provider exists, and no edge host goes through authentik. |
| `authentik-ldap` | `authentik` | `AUTHENTIK_TOKEN` — the `ashulab-ldap` outpost's token | The LDAP outpost Deployment `authentik-ldap` | Created by the operator from the outpost's generated token; the runbook holds the one-liner |
| `grafana-oidc` | `monitoring` | `GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET` | Grafana chart `envFromSecret`; `grafana.ini` reads it with `$__env{}` | Copy of `GRAFANA_CLIENT_SECRET` from `authentik-sso` |
| `pgadmin-oidc` | `databases` | `config_local.py` | Mounted at `/pgadmin4/config_local.py` by the chart | Generated file holding `OAUTH2_CONFIG`, with the client secret copied from `authentik-sso` |
| `koillection` | `koillection` | `APP_SECRET`, `JWT_PASSPHRASE`, `DB_NAME`, `DB_HOST`, `DB_USER`, `DB_PASSWORD` | The application pod's `env` | Existing Secret. `DB_HOST` is where the hostname moves; the file is also the documented rotation point for the password. `APP_SECRET` and `JWT_PASSPHRASE` were added on 2026-12-02 for 1.9.0, which made both mandatory: `openssl rand -hex 32` and `openssl rand -base64 24`, and rotating the passphrase signs every session out because the JWT keypair is regenerated at each start. |
| `vikunja-db` | `vikunja` | `VIKUNJA_DATABASE_PASSWORD` | The board pod's environment; the key name is Vikunja's own variable, so the chart needs no mapping | Created by [`runbooks/vikunja-database.md`](runbooks/vikunja-database.md) with `openssl rand -base64 24`, so the value is 32 characters. Deliberately **no** `databases/pg-vikunja` copy: this Secret is the only one, and losing it is repaired with `ALTER ROLE` plus a new Secret. |
| `litellm-db` | `litellm` | `password` | The gateway pod's `DATABASE_PASSWORD` (`secretKeyRef`) | Created by [`runbooks/postgres-add-database.md`](runbooks/postgres-add-database.md) with `openssl rand -hex 24` before the gateway's first sync, paired with `databases/pg-litellm`; the runbook's Step 5 logs the row. |
| `paperless-secret` | `paperless` | `PAPERLESS_SECRET_KEY` | Paperless-ngx pod (`secretKeyRef`), Django secret key; the app refuses to start without it | `openssl rand -base64 50 | tr -d '\n'`, held in Bitwarden. |
| `paperless-db` | `databases` | `password` | Whoever inspects the database; the role's hash is the truth | Created with `openssl rand -hex 24` and copied to `paperless-db` in `paperless`; the same value is `PAPERLESS_DBPASS` there. |
| `paperless-db` | `paperless` | `PAPERLESS_DBPASS` | Paperless-ngx pod (`secretKeyRef`) | Same value as `databases/paperless-db` |
| `paperless-admin` | `paperless` | `PAPERLESS_ADMIN_PASSWORD` | Paperless-ngx pod (`secretKeyRef`); creates the `admin` account on first start | Operator-generated with `openssl rand -hex 24`, held in Bitwarden; regular login is disabled after SSO works, so this is the break-glass |
| `paperless-oidc` | `paperless` | `SOCIALACCOUNT_PROVIDERS` | Paperless-ngx pod (`secretKeyRef`), django-allauth OpenID Connect JSON | Holds provider id `authentik`, client id `paperless`, the `PAPERLESS_CLIENT_SECRET` value as its `secret`, and `server_url` `https://authentik.kub.home.ashudev.com/application/o/paperless/.well-known/openid-configuration` |
| `paperless-mcp` | `paperless` | `PAPERLESS_TOKEN` | MCP sidecar (`secretKeyRef`); shared indexer/admin API token | Created in the Paperless UI (or via API) after the first sign-in and copied here by the operator; each MCP client still sends its own user token as `Authorization: Bearer <token>` |
| `minecraft-rcon` | `minecraft` | `password` | Paper's `RCON_PASSWORD` (`secretKeyRef`) for the cluster-only RCON Service on port `25575` | Created by hand before the pod's first start with `kubectl -n minecraft create secret generic minecraft-rcon --from-literal=password="$(openssl rand -hex 32)"`; the same value is `MINECRAFT_RCON_PASSWORD` in `~/.config/secrets/homelab.env`. Written by the operator into `homelab-k8s-minecraft-minecraft-rcon` when filing the vault note; the chart never renders the value and `hack/minecraft_ops.py` reads only the environment. |
| `backup-minecraft-rcon` | `backup` | `password` | The `nodes-streaming` backup job's RCON snapshot guard (`save-off` / `save-all flush` / `save-on`), read as `SNAPSHOT_RCON_PASSWORD` | Same value as `minecraft-rcon`'s `password`. Created by hand in the `backup` namespace before the first Minecraft snapshot with `kubectl -n backup create secret generic backup-minecraft-rcon --from-literal=password="$MINECRAFT_RCON_PASSWORD"`, because a Secret belongs to one namespace. The job reaches the Minecraft RCON Service only inside the cluster on port `25575`; nothing is exposed publicly. |

The application databases and their creation dates are listed in the log in
[`runbooks/postgres-add-database.md`](runbooks/postgres-add-database.md); the throwaway
`pg-acceptance` from the W2 restore drill is filed in the vault under `databases/` beside the live
ones.

Only the password keys hold secrets; `DB_NAME`, `DB_HOST` and `DB_USER` live in
the Secret because the chart reads them there, not because they are sensitive.

Rotation is therefore two writes and one statement: update both Secrets, then
`ALTER ROLE <app> PASSWORD '<new value>'`, then restart the application pod. The procedure, in
order and with the checks at each step, is
[`running-it/rotate-a-secret.md`](running-it/rotate-a-secret.md). Changing only one of the two
copies is the failure mode: the application keeps working until its next restart, then fails
authentication for no visible reason.

## Secrets no chart declares

ArgoCD is installed from the upstream chart, so its own Secrets are not in the tables above. They are
filed in the vault under the same `homelab-k8s-<namespace>-<name>` name, because a rebuild should not
have to guess which rule a Secret follows.

| Secret | Namespace | Keys | What it is | Filed as |
|---|---|---|---|---|
| `argocd-secret` | `argocd` | `server.secretkey`, `dex.authentik.clientSecret`, `admin.password`, `admin.passwordMtime` | ArgoCD's token signing key, the dex client secret it presents to authentik, and the local `admin` password hash | `homelab-k8s-argocd-argocd-secret` |
| `argocd-redis` | `argocd` | `auth` | the password ArgoCD's server, repo server and controller share with its bundled Redis | `homelab-k8s-argocd-argocd-redis` |
| `argocd-initial-admin-secret` | `argocd` | `password` | the first-login password of the `admin` account, which SSO does not replace | `homelab-k8s-argocd-argocd-initial-admin-secret` |
| `git-creds` | `argocd` | `sshPrivateKey` | an SSH key for a repository added over SSH. Every Application here uses HTTPS, and `argocd/repo-*` hold only a URL, a project and a type, so nothing reads it | `homelab-k8s-argocd-git-creds` |

The two `argocd/repo-*` entries are repository declarations rather than credentials;
`repo-3970616075` still points at `charts.longhorn.io`, which no longer has a consumer.

Nothing else is unaccounted for: the eight Secrets that outlived retired applications were deleted
with their vault notes on 2026-11-23 (card #477). They were `mullvad`, `qbit-manage`, `readarr`,
`tdarr-auth`, `upgradinatorr`, `syncthing-backup`, the `filebrowser` Secret the chart before the
Quantum one left behind, and `authentik-postgresql-secrets`; no Deployment, Job or chart referenced
any of them, and the two that carried a working credential at the source — the Mullvad WireGuard key
and the qBittorrent admin login — were left for the operator to revoke or rotate themselves.

## Host-held Woodpecker secrets on ovh-box-1 and nas

Woodpecker CI runs its server on the public VPS `ovh-box-1`, outside the cluster, so its credentials
are not Kubernetes Secrets. They belong in the vault under `homelab-host-ovh-box-1-woodpecker` and
reach the container as environment variables through `~/.config/secrets/homelab.env` and the
`woodpecker` Ansible role. The homelab CI agent on `nas` also holds `WOODPECKER_AGENT_SECRET` in
`/etc/woodpecker/agent.env` (root, mode `0600`). Because both agents share that token, rotate it if
`nas` is ever compromised; a holder can register an agent against the public server. No value is in
this repository.

| Key | What it is |
|---|---|
| `WOODPECKER_GITHUB_CLIENT` | the GitHub OAuth app's client ID, public in a browser redirect but kept with the pair so a rebuild does not open the app settings |
| `WOODPECKER_GITHUB_SECRET` | the GitHub OAuth app's client secret, the key the server sets as `WOODPECKER_GITHUB_SECRET` |
| `WOODPECKER_AGENT_SECRET` | the shared token the server and both agents (`ovh-box-1` and `nas`) present to each other |
| `WOODPECKER_GRPC_SECRET` | the server's gRPC signing secret; persisted so agent sessions survive a server restart |

Woodpecker generates a per-repository webhook secret itself when the repository is activated; it is
not a host-held setting and has no server environment variable. The operator's user API token for
`https://ci.ashudev.com/api` is `WOODPECKER_API_KEY` in `~/.config/secrets/homelab.env` and the
`homelab-env` vault note. The GitHub OAuth app's callback URL is `https://ci.ashudev.com/authorize`;
the runbook [Woodpecker CI](runbooks/woodpecker-ci.md) records the sign-in and activation steps. DNS
for `ci.ashudev.com` is the infrastructure repository's job.

## What goes wrong without them

| Symptom | Cause |
|---|---|
| Pod `CreateContainerConfigError`, event `secret "…" not found` | The Secret is missing, was created in the wrong namespace, or the key inside it is renamed. |
| `Job/postgres-bootstrap` runs and fails, exporter sidecar never ready | The Secrets exist with the expected keys, so the pod starts, and the SQL fails: the server did not accept connections within the 300 s wait, or the superuser password does not match the one that initialised `PGDATA`. A missing Secret or key never gets this far — its pod waits in `CreateContainerConfigError`. A Job that has already failed stays failed — its name is content-addressed and it has no TTL, so a sync does not re-run it; delete it and sync: `kubectl -n databases delete job -l app=postgres-bootstrap`. |
| `password authentication failed for user "backup"` in the dump Job's logs | `pg-backup` holds a different value from the one the role was created with. |
| Dump Job fails and `/dumps` stays empty | Not a Secret problem. A dump is due — the `vikunja` database exists — so a red Job means one database listed on the instance is unreachable, or the `backup` role lacks `CONNECT` on it. The CronJob exits non-zero rather than reporting a false success, which is the point: read its logs for the database name that failed, and fix that grant, don't hunt a Secret. |

## Related

- The chart: `cluster/helm/databases/postgres/`.
- The design: [`superpowers/specs/2026-11-13-postgresql-design.md`](superpowers/specs/2026-11-13-postgresql-design.md)
  §6.5 (roles and databases), §6.6 (secrets).
- Offsite copies of the dumps are W4 and do not exist yet; this file is an inventory, not a backup.
