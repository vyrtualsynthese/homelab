# prowlarr

Prowlarr manages indexers and proxies search requests to Sonarr, Radarr and the other *arr apps. It
follows the chart contract in [`docs/charts/README.md`](../../../../docs/charts/README.md); the shape
is copied from `media-stack/autobrr`, with the differences this app needs.

## Upstream

- Website: https://prowlarr.com/
- Docs: https://wiki.servarr.com/prowlarr
- Source: https://github.com/Prowlarr/Prowlarr
- Image: https://docs.linuxserver.io/images/docker-prowlarr/

## How this chart is deployed here

Not with `helm install`. ArgoCD renders it from
`cluster/argocd/projects/media-stack/prowlarr.yaml`, using the chart in this directory and
`values.yaml` next to it. The release name is the Application name, `prowlarr`, so every object lands
on the `prowlarr` / `prowlarr-config` names.

```bash
# what the cluster will render, exactly
helm template prowlarr cluster/helm/media-stack/prowlarr --namespace media-stack
```

## What the values control

| Value | Purpose | Default |
|---|---|---|
| `image.repository`, `image.tag` | Image. Tag is always pinned. | `ghcr.io/linuxserver/prowlarr`, `3.2.1.5871-ls174` |
| `strategy` | Deployment strategy. Must stay `Recreate` with a config volume. | `Recreate` |
| `service.port` | Port the Service exposes, and what the IngressRoute points at. | `9696` |
| `container.port` | Only set when the app listens on a different port than the Service. | `null` (falls back to `service.port`) |
| `ingressRoute.*` | Traefik CRD routing: host, entry points, middlewares, TLS. | `prowlarr.kub.internal`, `websecure`, TLS from the cluster default certificate; `web` redirects |
| `storage.*` | The config claim: class, size, mount path, or reuse an existing claim. | `local-path`, `128Mi`, `/config` |
| `env` | Non-secret variables, rendered **inline** into the container. Changing one rolls the pod. | `TZ`, `PUID`, `PGID`, log level |
| `extraEnv` | Variables sourced from a Secret, as `{ name, valueFrom }`. | `[]` |
| `nodeSelector` | Node pin. Every workload is pinned. | `kubernetes.io/hostname: streaming` |
| `probes.{startup,liveness,readiness}` | HTTP probes on `/ping`. Startup gates the other two through a first start after an upgrade. | enabled; startup 5s × 30, liveness 20s delay, readiness 10s delay |
| `securityContext` | Container hardening that does not break the LinuxServer init. | no privilege escalation |
| `resources` | Scheduler reservation and memory limit, sized from Prometheus. No CPU limit. | `10m`/`352Mi` request, `1Gi` memory limit |
| `exportarr.*` | The metrics sidecar: image, port, API-key Secret reference and resources. See **Metrics** for rotation. | enabled on port 9707 |

## LinuxServer image and the UID trap

This is a LinuxServer image: it starts as **root**, prepares `/config`, then drops to `PUID`/`PGID`.
That is why the values set `PUID`/`PGID` to `1100` and **do not** set `runAsNonRoot` or `runAsUser`.
Running the container directly as 1100 prevents the init from doing its job and the app never starts.

The consequence is that this chart cannot take the non-root hardening `autobrr` uses. It does set
`allowPrivilegeEscalation: false` and the `RuntimeDefault` seccomp profile, which the init tolerates.
Dropping all capabilities is also not possible here: the init needs to change ownership and switch
user, and without that it cannot hand the app to 1100. Say so in review rather than adding a setting
that looks stricter and stops the pod.

`local-path` is hostPath-backed, so the kubelet does **not** apply `fsGroup` ownership — which is why
`fsGroup` is absent rather than set to something plausible. Prowlarr's config directory is already
owned by 1100 because the app has been writing it that way. A freshly provisioned claim starts
root-owned, so a claim recreated from scratch needs a `chown -R 1100:1100` on its node before the pod
can write; the `autobrr` README describes the procedure.

## Probes

| Probe | Path | Behaviour |
|---|---|---|
| startup | `/ping` | Runs before the other two; 5s × 30 = 150s budget |
| liveness | `/ping` | `{"status":"OK"}` once the web stack is serving |
| readiness | `/ping` | Same endpoint on purpose (see below) |

`/ping` is Prowlarr's own unauthenticated health endpoint. The API also has `/api/v1/health`, which
would be a stronger readiness check, but it requires the API key and a Kubernetes probe cannot read a
Secret. Putting the key in a literal header would put it in the Deployment manifest, so the chart
does not.

Liveness and readiness share the endpoint, as in `flaresolverr`: Prowlarr's only dependency is its
SQLite database on the config volume, and a database that cannot be opened stops the process from
starting instead of leaving a running pod that cannot serve. There is therefore no dependency whose
failure readiness could report separately.

## Logs

The app logs at `warn`, not at the default `info`. Fluent Bit tails every container on every node and
ships every line to Loki without a filter, so the app's own level is the only place the volume can be
cut. At `info`, Prowlarr writes a line per HTTP request, indexer sync and search.

Both knobs are set, because they address different sinks:

| Variable | Value | Sink |
|---|---|---|
| `PROWLARR__LOG__LEVEL` | `warn` | the log file on the config volume |
| `PROWLARR__LOG__CONSOLELEVEL` | `warn` | stdout, which Fluent Bit ships to Loki |

Raise both while debugging, then put them back. The operational record is the indexer, history and
health views in the UI, not the log stream.

## Metrics

The chart runs `exportarr` as a sidecar (a second container in the same pod). The `exportarr` values
block owns the listener, the `prometheus.io/*` annotations and the API-key reference together, so
disabling it removes the sidecar and the annotations in one edit and the announced port cannot drift
from the listener. The metrics port stays off the Service: Prometheus scrapes the pod IP through the
`kubernetes-pods` job.

The sidecar is pinned to `v2.3.0`, the newest published exportarr release (August 2025). A v3 rewrite
exists on `main` with no tag and no image; do not move to it. `APIKEY` is exportarr v1's spelling of
`API_KEY`, and v2.3 still accepts it, which is why this chart uses that name.

The key comes from the `prowlarr` Secret (`secret` key); the app's own `config.xml` is not mounted
into the sidecar. A key that no longer matches the app makes every collector answer HTTP 401,
`/metrics` answer 500 and the Prometheus target go down — while the pod stays `Ready`, because no
probe covers the exporter. The query that catches it:

```
up{job="kubernetes-pods", pod=~"prowlarr.*"}
```

`PROWLARR_API_KEY` in `~/.config/secrets/homelab.env` holds the key Prowlarr is running with (see
[`docs/observability-conventions.md`](../../../../docs/observability-conventions.md)). To rotate the
Secret, from the operator's shell:

```bash
. ~/.config/secrets/homelab.env
kubectl -n media-stack patch secret prowlarr --type merge \
  -p "$(printf '{"data":{"secret":"%s"}}' "$(printf %s "$PROWLARR_API_KEY" | base64 -w0)")"
kubectl -n media-stack delete pod -l app.kubernetes.io/name=prowlarr
```

`patch` rather than `create secret --dry-run | kubectl apply`: the latter replaces the whole `data`
map and would drop any other key in that Secret. The pod has to be replaced afterwards, because the
sidecar reads the variable when the container starts. The value must be 20–32 alphanumeric
characters; exportarr refuses to start otherwise, so a stray newline is a crash-loop, not a 401.

Wiring verified working on 2026-11-12 after rotating the key: target `up`, `/metrics` HTTP 200, 21
indexers reported.

## Ingress

Always a Traefik `IngressRoute`, never `networking.k8s.io/v1` Ingress. The API group is a value
(`ingressRoute.apiVersion`) so the Traefik v3 migration becomes a values edit rather than a template
edit. It must stay `traefik.io/v1alpha1` while the cluster runs Traefik 2.x.

`kub.internal` hosts are served over TLS from the cluster default certificate, with `web` redirecting; they resolve through the Pi-hole wildcard
record. Hosts under `kub.home.ashudev.com` use `websecure` and are served from the `ashudev.com`
wildcard certificate; no route in this chart asks for a certificate of its own.

### The `/api` exemption

The `prowlarr` IngressRoute carries a second rule on the same host, `PathPrefix(/api)` with
`priority: 100`, whose middleware list is `lan-only` alone (`ingressRoute.apiBypassMiddlewares`).
A script cannot complete an authentik sign-in redirect, so `/api` was unusable from a shell while the
gate covered the whole host — the same problem the two bazarr charts solved first. It matters more
here than elsewhere: Prowlarr's API is how the other applications talk to it.

Prowlarr's API is not part of the browser session anyway: every `/api/v1` request must carry
`X-Api-Key`, and a request without one is refused by Prowlarr itself with `401`. The gate and the key
check were stacked on top of each other, not alternatives, so dropping the gate on this path leaves
the key as the control. `lan-only` stays, so the API answers the LAN, WireGuard and the pod
network that middleware already allows — never the internet. The UI route keeps its gate. Set `ingressRoute.apiBypassMiddlewares: []` to close the
exemption again; the second rule then stops rendering.

## Custom indexer definitions

`files/*-raw.yml` are copies of Prowlarr's bundled Cardigann definitions for indexers that do not
advertise raw search, each with `caps.allowrawsearch: true` added and its own id and name
(`<id>-raw`, `<Name> (Raw)`). They are rendered into a ConfigMap and mounted at
`/config/Definitions/Custom`, where Prowlarr reads custom definitions and leaves them alone when it
updates the bundled set.

The flag exists because Lidarr 3.1.6, Radarr 7.0.3 and Sonarr 4.0.20 send a cleaned search query
unless Prowlarr's Torznab capabilities advertise `searchEngine="raw"`. Their cleaner decomposes text
and strips Unicode `NonSpacingMark`; Japanese dakuten and handakuten decompose into those marks, so
`ぱ` becomes `は`, and accented Latin letters lose their accent. With the custom definitions the
capabilities carry `searchEngine="raw"` and the applications send the title untouched.

The files cover the affected Cardigann indexers: `jpopsuki`, `digitalcore-api`, `scenetime-api`,
`hdspace`, `cathoderaytube`, `milkie`, `seedpool-api`, `bangumi-moe`, `thepiratebay`, `nekobt`,
`shanaproject` and `tokyotosho`. TorrentLeech, Torrent9, World-torrent and Nyaa.si already advertise
raw search upstream.

For each one, switch the Prowlarr indexer to the matching **<Name> (Raw)** definition with the same
credentials and settings as its stock indexer, then disable the stock one. Prowlarr syncs the
changed indexer to every connected application. The files have to be updated by hand if Prowlarr
changes a bundled definition. Prowlarr's built-in C# indexers — AvistaZ, ImmortalSeed, SpeedCD,
AlphaRatio and SubsPlease — do not use Cardigann files and cannot advertise raw search this way;
they stay on the cleaned query until Prowlarr changes their code.

## Files

| File | Renders |
|---|---|
| `templates/deployment.yaml` | the Deployment, the inline env and the exportarr sidecar |
| `templates/service.yaml` | the ClusterIP Service |
| `templates/serviceaccount.yaml` | the ServiceAccount |
| `templates/persistentvolumeclaim.yaml` | the config claim, only when `storage.enabled` and no `existingClaim` |
| `templates/configmap-definitions.yaml` | the custom indexer definitions ConfigMap |
| `templates/ingressroute.yaml` | the Traefik IngressRoute |
| `templates/NOTES.txt` | the install notes |

The application's own configuration stays in its SQLite database on the claim; the only ConfigMap
holds the custom indexer definitions described above.

## Uninstalling

The config claim is created by this chart, so deleting the release deletes the claim. Take a copy
first if it holds anything you want.

<!-- chart-contract: readiness exempt — readiness shares /ping with liveness because no separate unauthenticated dependency-health endpoint exists -->
