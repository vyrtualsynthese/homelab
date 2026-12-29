# feed-bridge

Turns two official update APIs that ship no RSS or Atom feed into Atom feeds for FreshRSS:

- `/minecraft.xml` — Minecraft: Java Edition **releases** only, from Mojang's
  `launchercontent.mojang.com` patch-notes JSON, with the full release notes and image of each
  release. Snapshots, release candidates and pre-releases are filtered out.
- `/paper.xml` — PaperMC **stable** builds only, from the `fill.papermc.io` v3 API, naming each
  build's commits. Alpha and beta builds are filtered out.

The chart follows the contract in [`docs/charts/README.md`](../../../../docs/charts/README.md).

## How this chart is deployed here

ArgoCD renders it from `cluster/argocd/projects/news/feed-bridge.yaml`. The Service `feed-bridge`
is cluster-internal only: FreshRSS fetches it at
`http://feed-bridge.news.svc.cluster.local:8080/minecraft.xml` and `/paper.xml`, and the `news`
network policy allows that one hop and the bridge's own HTTPS outbound to Mojang and PaperMC.

There is no configuration volume and no persisted state. Both feeds are cached in memory for
`FEED_CACHE_SECONDS` (default 15 minutes), and the last good document is served if an upstream API
fails.

| Value | Purpose | Default |
|---|---|---|
| `image.repository`, `image.tag` | Image. Pinned to a digest; `appVersion` is the Python minor version. | `python`, `3.12-alpine@sha256:…` |
| `service.port` | Container port, Service port and probe port. | `8080` |
| `env` | Port, cache lifetime, item count and Python runtime flags. | `PORT=8080`, `FEED_CACHE_SECONDS=900`, `FEED_MAX_ITEMS=10` |
| `probes.*` | HTTP `/healthz` for liveness and `/readyz` for readiness; the readiness probe does not call upstreams. | enabled |
| `resources` | A small protection ceiling. | `5m`/`32Mi` request, `96Mi` limit |
| `nodeSelector` | Node pin, next to FreshRSS. | `kubernetes.io/hostname: nuc0` |
