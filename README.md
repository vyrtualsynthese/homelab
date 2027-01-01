# Homelab

[![OpenSSF Best Practices](https://img.shields.io/badge/OpenSSF%20Best%20Practices-not%20yet%20certified-lightgrey)](https://www.bestpractices.dev/)

A Kubernetes-first homelab: six hand-built machines, one K3s cluster, GitOps through ArgoCD, and
Ansible for host preparation. It runs day-to-day services and doubles as a platform-engineering
portfolio.

> **The rebuild is over.** The storage layer lost to a disk failure in 2026 has been rebuilt on
> `local-path` and the NFS classes, and every workload is running. What changed, and why it deviates
> from what this file used to claim, is recorded in [`docs/`](docs/README.md).

## Current state

| Thing | Reality on the cluster, 2026-12-26 |
|---|---|
| K3s | `v1.36.6+k3s1` on all four nodes, containerd `2.3.7-k3s1.36`, embedded etcd |
| Ingress | Traefik `3.8.3`, chart `43.3.1`, owned by this repository since 2026-11-21; it was the K3s addon until then |
| Storage | `local-path` for configuration, the NFS classes for media and data. **No replicated storage:** Longhorn was abandoned after the disk failure and its volumes are gone |
| Applications | ArgoCD Applications under `cluster/argocd/projects/`; no pod is `Pending` |
| GitOps coverage | Auto-sync is enabled per Application from the ArgoCD UI; no project manifest in git records it, and a PR that adds `syncPolicy.automated` is a regression (see `AGENTS.md` §7.1) |
| Backups | Restic repositories for the four cluster streams in one OVH bucket, copied nightly to a Scaleway bucket, plus the two edge Pi repositories; seven jobs in all. Every run completes, and `backup-verify` proves each stream is still advancing |
| Observability | Prometheus, Grafana and Loki on `nas`, Fluent Bit on all four nodes; Grafana evaluates the alert rules, and a relay writes a card on the `alerts` board |

The pages under [`docs/`](docs/README.md) are the authority on every row;
[`docs/how-it-works/`](docs/how-it-works/README.md) is the place to start.

## Architecture

```mermaid
flowchart LR
  Git[(Git repo)] -->|sync develop| ArgoCD[ArgoCD root app]
  ArgoCD --> Apps[cluster/argocd/projects/**]
  Apps --> Charts[cluster/helm/**]
  Charts --> Pods[Workloads]
  Pods --> LP[(local-path: config)]
  Pods --> NFS[(NFS classes: media)]
  Traefik[Traefik] --> Pods
  Ansible[ansible/] -.host prep.-> Nodes[K3s nodes]
```

```mermaid
flowchart TB
  WAN[(Internet)] --> Router[Livebox: DHCP + NAT]
  Router --> Switch[Core switch]
  subgraph Cluster["K3s cluster"]
    Nas["nas — worker<br/>12 vCPU / 64 GiB<br/>~30 TB HDD + 2 TiB NVMe<br/>NFS exports"]
    Str["streaming — control plane<br/>16 vCPU / 32 GiB<br/>NVIDIA GPU"]
    Nuc["nuc0 — control plane<br/>8 vCPU / 32 GiB"]
    Rbp2["rbp2 — control plane<br/>Raspberry Pi 4 + SSD"]
  end
  Router --> Rbp0["rbp0 — Pi-hole + WireGuard"]
  Router --> Rbp1["rbp1 — Pi-hole + WireGuard"]
  Switch --> Cluster
```

The two Pi-holes are the LAN's DNS; the router does DHCP and NAT. K3s uses embedded etcd, so
control-plane quorum is two of three — never restart or upgrade two servers at once.

## How a change reaches the cluster

Commit to `develop` → the ArgoCD root app (`cluster/argocd/argocd-root.yaml`) syncs
`cluster/argocd` recursively → each Application under `projects/**` syncs its own source.

- `cluster/argocd/projects/**` holds **Applications**, despite the folder name.
- Editing `cluster/helm/**` takes effect when the commit reaches `develop`.
- Never `kubectl edit` or `kubectl apply` a resource ArgoCD manages; drift is fixed in git.
- `cluster/infrastructure/**` is **not** referenced by any Application and is applied by hand.
- Auto-sync is switched on from the ArgoCD UI rather than from git, because that is faster while
  debugging. The root app does not reconcile that field, so writing `syncPolicy.automated` in a
  project Application is a regression that git cannot keep true; see `AGENTS.md` §7.1.

## Storage

| Class | Use |
|---|---|
| `local-path` (default) | application configuration, node-bound |
| `plex-media`, `nfs-audio`, `nfs-books`, `qbittorrent-download`, `nfs-syncthing`, `nfs-paperless`, `stash-nfs` | media and data on the NAS, one class per export |
| `traefik-nfs` | Traefik's ACME certificate store, on the NAS |

`local-path` volumes are tied to one node. Every workload is pinned to a named node and its
configuration volume lands on that same node; there is no failover, by design.

## Repository map

```
ansible/                  host playbooks (see the caveat in ansible/README.MD)
cluster/argocd/           root Application + per-app Applications (CRLF line endings)
cluster/helm/             hand-maintained charts: local charts and wrapper charts around upstream ones
cluster/infrastructure/   CoreDNS overrides, the system-upgrade controller, Traefik middlewares and TLS — applied by hand
kubectl/                  standalone manifests and one-shot helpers
docs/                     audit, design, plans, runbooks — the authoritative documents
```

## Documentation

Everything authoritative sits in `docs/`, and [`docs/README.md`](docs/README.md) indexes it. The
three files that used to describe this repo (`TODO.MD`, `REBUILD.md`, and an earlier version of this
README) were deleted on 2026-11-11 because they disagreed with each other and with the cluster.

## Validating before a commit

```bash
# every local check at once: charts, labels, contract, docs, exposure, versions, keys, tests
hack/check-all.sh

# one step at a time (see --help for the list), e.g. documentation only
hack/check-all.sh --only docs

# check that ArgoCD references resolve (CRLF-safe)
while read -r p; do [ -d "$p" ] || echo "BROKEN PATH $p"; done < <(
  grep -rh '^    path:' cluster/argocd/projects | sed 's/^    path: *//' | tr -d "\"' \r")
```

A chart that pins an upstream dependency commits no `charts/` directory: `hack/check-charts.sh` runs
`helm dependency build` for it in a temporary copy and renders every chart with its own
`values.yaml`, so a fresh clone needs no manual build and no hand-kept list of exceptions.

## Conventions

Two-space YAML with lowercase keys. Files under `cluster/argocd/**` use CRLF. Ingress is Traefik
CRDs only, never `networking.k8s.io/v1`. Secrets are never committed. LinuxServer workloads keep
`TZ=Europe/Paris`, `PUID=1100`, `PGID=1100`.

`AGENTS.md` holds the operating notes for agents working in this repo, including the conventions in
more detail.
