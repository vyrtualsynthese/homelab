# The homelab in one page

> **In one line.** Four cluster nodes and two edge Pis, one door for traffic (Traefik), one door for
> change (a commit on `develop`), and five rules that explain most of what looks odd at first.
>
> **Use it when** you want the shape of the place before opening a topic page, or you are explaining it
> to someone · **Verified** 2026-12-16 · **Kind:** explanation
>
> **Sources** `AGENTS.md` §1, `mkdocs.yml`, the topic pages this one indexes

## Four nodes, two edge Pis

`nas` holds the media library, qBittorrent and its download export, and the monitoring stack. `nuc0`
runs the general catalogue, authentik included. `streaming` has the GPU and runs Plex and the *arr
apps (Sonarr, Radarr, Lidarr and Prowlarr, the tools that fetch and organise media). `rbp2` runs
nothing but the control plane. Two
Pis outside the cluster, `rbp0` and `rbp1`, answer DNS and the VPN. Which machine a pod belongs to, and
what a dead node takes with it: [Nodes](nodes.md).

## The path a request takes

You type a name in a browser. The house router forwards ports 80 and 443 to the cluster, and Traefik
answers on whichever cluster address the client reached. It routes on one thing, the `Host` header,
runs the middlewares the route names, and forwards to a single Service. The pod behind it reads its
database over the network, or its files from `nas` over NFS.

```mermaid
flowchart LR
  b["browser"] --> r["house router<br/>80 / 443"]
  r --> t["Traefik in kube-system<br/>matches on Host"]
  t --> m["middlewares<br/>lan-only · authentik-forwardauth"]
  m -->|allowed| svc[Service] --> pod["application pod"]
  pod --> pg[("PostgreSQL on nas")]
  pod --> nfs[("NFS library on nas")]
```

No route, no access: everything hangs off that arrow. [Network](network.md) owns the names, the
gate and the certificates; [Storage](storage.md) owns what the pod reads and what is lost when a
disk dies.

## The path a commit takes

The cluster is not edited by hand. You change a file on a branch, open a pull request, and merge it
into `develop`. ArgoCD compares `develop` with what is running and applies the difference: it renders
the chart and the pod is replaced, still on the machine its chart names.

```mermaid
flowchart LR
  edit["edit a file"] --> br["branch"] --> pr["pull request"] --> dev["merge to develop"]
  dev --> argo["ArgoCD<br/>compares git and cluster"]
  argo --> pod["new pod,<br/>pinned to its node"]
  adhoc["never: kubectl edit"] -.->|reverted by selfHeal| argo
```

A commit on a branch changes nothing, and a manual `kubectl edit` on a managed resource is undone at
the next comparison. [GitOps](gitops.md) carries the repository layout, the four ways a chart is
consumed, and the one application that does record automation.

## Five things to remember

1. **Every workload is pinned** to a named machine with
   `nodeSelector: kubernetes.io/hostname`. The DaemonSets are the deliberate exception: one pod per
   machine is their point.
2. **Configuration lives on `local-path`**: a directory on one machine's disk, created where the first
   pod lands. There is no replicated volume and no failover. Losing that disk loses the data on it
   since the last nightly backup — [Backups](backups.md) says which directories those are.
3. **GitOps is the only door for applications.** A merge to `develop` is a deployment; a hand edit is
   drift that gets reverted. Secrets and `cluster/infrastructure/` are the documented exceptions.
4. **Every non-public route carries `lan-only`.** The router forwards 80 and 443 to the cluster and
   Traefik decides on `Host` alone, so a route without the gate answers the internet the moment its
   hostname exists.
5. **Native SSO first.** An app that speaks OIDC uses it. The forward-auth gate serves everyone who
   passed as the same anonymous person, so it is the fallback, not the default.

Rules 1 to 3, and what broke in 2026, are argued in
[Why the estate is shaped this way](https://github.com/vyrtualsynthese/handbook/blob/main/docs/estate/why-it-is-shaped-this-way.md);
rule 4 is [Network](network.md), rule 5 is [Identity](identity.md).

## Where to go next

| Page | Answers |
|---|---|
| [Why the estate is shaped this way](https://github.com/vyrtualsynthese/handbook/blob/main/docs/estate/why-it-is-shaped-this-way.md) | what failed, and the constraints that became rules — in the handbook |
| [Nodes](nodes.md) | which machines exist, placement, heat, what one loss costs |
| [GitOps](gitops.md) | how a commit becomes a pod, and what to edit for a change |
| [Storage](storage.md) | `local-path` against NFS, claim naming, Longhorn's corpse |
| [Backups](backups.md) | what leaves the machine each night, what is deliberately left, and how a stream is proved alive — the procedures are [the Backups tab](../backup/README.md) |
| [Network](network.md) | DNS names, the LAN gate, TLS with the internal CA, public hostnames |
| [Identity](identity.md) | authentik, the groups, and the three ways a route can be protected |
| [Observability](observability.md) | what watches the cluster, what alerts, and what it misses |
| [Media](media.md) | the pipeline from indexer (a site that lists releases) to playback, and the books pair |
| [Minecraft](minecraft-onboarding.md) | version, adresse, whitelist, règles et mods pour rejoindre le serveur (guide joueur) |
| [Applications](applications.md) | the catalogue: every application, its node, route and protection |

What is broken right now is not a page. [Every day](../running-it/every-day.md) gives the commands
that ask the cluster, and ArgoCD's application list is the live view; nothing here carries a count,
because a count is wrong within a day.
