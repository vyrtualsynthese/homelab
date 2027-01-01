# network-policy

One namespace's ingress floor and egress fence, and the allows its consumers need on top of them.

Every pod in this cluster shares one flat network: any pod reaches any Service, whatever namespace it
lives in, so a compromised Plex or Seerr can open PostgreSQL, authentik, the CrowdSec LAPI and
Prometheus. The only credential standing in the way is each service's own login. This chart is the
first layer that stops at the packet: a namespace gets a policy that denies every inbound and every
outbound connection, then one object per consumer that opens exactly the port that consumer uses, in
each direction.

## What it renders

Every object is in `networking.k8s.io/v1`:

| Object | When | What it does |
|---|---|---|
| `default-deny-ingress` | `defaultDeny: true` | selects every pod in the namespace (`podSelector: {}`) and lists no ingress rule, so every inbound connection is refused |
| `default-deny-egress` | `egress.defaultDeny: true` | selects every pod and lists no egress rule, so every outbound connection is refused |
| `allow-<name>` | one per `accept` entry | selects one pod and opens the ports named there to the peers named there |
| `allow-egress-dns` | `egress.defaultDeny: true` | selects every pod and opens DNS to `kube-system/kube-dns` on 53/TCP and 53/UDP; the chart renders it because a values file must not be able to forget it |
| `allow-egress-<name>` | one per `egress.allow` entry | selects one pod and opens the destinations named there |

NetworkPolicies are additive, so the allows open their ports on top of the floor and nothing else gets
in or out. The two floors are separate switches — `defaultDeny` and `egress.defaultDeny` — so egress
can be rolled back by one value without touching an ingress floor that is already proven.

## One Application per namespace

The chart is rendered once per namespace, each time with its own file under `values/`, so a rollout
is one namespace at a time and a rollback is one Application deleted. All twenty-five values files
carry both floors: the first five from 2026-11-26 (security from 2026-12-10), the remaining
nineteen took their egress fence from card #1671 and their ingress floor from card #1618, both on
2026-12-15, and `litellm` arrived with both on 2026-12-15. The two other workload namespaces, `authentik` and `argocd`, keep the NetworkPolicies
their own charts render and are not in this table: `authentik` already carries an ingress and egress
policy, while `argocd` carries ingress-only policies and no egress fence.

| Application | Namespace | Values file |
|---|---|---|
| `network-policy-ashudev` | `ashudev` | `values/ashudev.yaml` |
| `network-policy-ashuvidz` | `ashuvidz` | `values/ashuvidz.yaml` |
| `network-policy-backup` | `backup` | `values/backup.yaml` |
| `network-policy-dashy` | `dashy` | `values/dashy.yaml` |
| `network-policy-databases` | `databases` | `values/databases.yaml` |
| `network-policy-default` | `default` | `values/default.yaml` |
| `network-policy-docs` | `docs` | `values/docs.yaml` |
| `network-policy-filebrowser` | `filebrowser` | `values/filebrowser.yaml` |
| `network-policy-gpu-operator` | `gpu-operator` | `values/gpu-operator.yaml` |
| `network-policy-koillection` | `koillection` | `values/koillection.yaml` |
| `network-policy-litellm` | `litellm` | `values/litellm.yaml` |
| `network-policy-kube-node-lease` | `kube-node-lease` | `values/kube-node-lease.yaml` |
| `network-policy-kube-public` | `kube-public` | `values/kube-public.yaml` |
| `network-policy-kube-system` | `kube-system` | `values/kube-system.yaml` |
| `network-policy-media-stack` | `media-stack` | `values/media-stack.yaml` |
| `network-policy-minecraft` | `minecraft` | `values/minecraft.yaml` |
| `network-policy-monitoring` | `monitoring` | `values/monitoring.yaml` |
| `network-policy-n8n` | `n8n` | `values/n8n.yaml` |
| `network-policy-news` | `news` | `values/news.yaml` |
| `network-policy-renovate` | `renovate` | `values/renovate.yaml` |
| `network-policy-security` | `security` | `values/security.yaml` |
| `network-policy-syncthing` | `syncthing` | `values/syncthing.yaml` |
| `network-policy-system-upgrade` | `system-upgrade` | `values/system-upgrade.yaml` |
| `network-policy-thelounge` | `thelounge` | `values/thelounge.yaml` |
| `network-policy-vikunja` | `vikunja` | `values/vikunja.yaml` |

`security` is the namespace where a missing allow is quiet. Its AppSec listener on `7422` is called
by the Traefik plugin alone, and that plugin is fail-open on every error path: a floor that forgets
the Traefik peer leaves the WAF inspecting nothing while every route still returns its page and every
scrape still reports. The same is true one hop later — AppSec validates its key against the LAPI on
`8080` — so both entries are written as listeners' callers rather than as a port list.

The CrowdSec firewall bouncer is the peer a selector cannot name: it is a systemd service on
`streaming`. **Node-originated traffic is policed on this cluster** — kube-router rejects it on the
LAPI's own node — and **kube-proxy SNATs it first**: a Service packet whose source is outside the
cluster CIDR is masqueraded to the node's `flannel.1` address, so the LAPI sees `10.42.3.0` and never
the LAN address. Measured 2026-12-10: the LAPI answered a pod on `nas`, refused `streaming`, and a
`tcpdump` on `nas` showed the SYN arriving from `10.42.3.0`. The peer is therefore the node's
pod-network address (`/32`) on `8080`; a peer on the LAN address looks right and changes nothing.
Without it the bouncer crash-loops, no ban set is applied, and the only alert that says so is
`SecurityStackBlind`.

`media-stack` needed a different measurement. Its twenty-two applications call each other on
addresses held in each application's own database rather than in its chart, so a matrix read from git
would be a guess. `values/media-stack.yaml` names, above the rules, the API or file each pair was
read from on 2026-11-26 — an app's settings endpoint, its mounted config, or its own log. `qbit-manage`
joined the matrix when its cleanup job was added and calls `qbittorrent:8080`. The NFS
provisioner pods accept nothing and have no entry; Unpackerr has no listener.

A values file is the matrix a reviewer reads. `accept[].from[]` takes:

| Key | Meaning |
|---|---|
| `namespace` | a pod in that namespace, matched through `kubernetes.io/metadata.name`; omit it for this namespace |
| `podSelector` | narrow to these pod labels; with `namespace` it names one pod of another namespace |
| `cidr` | one address, not a pod, rendered as `ipBlock` — the shape a host service on a node needs. `/32` only (`/128` for IPv6), and it takes no `namespace` and no `podSelector` |
| `allNamespaces` | every pod in every namespace, rendered as an empty `namespaceSelector`; a peer is one of the five shapes, so it takes no `namespace`, `podSelector`, `cidr` or `allSources`. CoreDNS uses it for 53 from every pod |
| `allSources` | every source address, rendered as `ipBlock: 0.0.0.0/0`; it takes no `namespace`, `podSelector`, `cidr` or `allNamespaces`, and only the public entry points use it: Traefik and its ServiceLB pods |
| `ports` | the TCP ports that peer may use, as numbers |
| `udpPorts` | the UDP ports that peer may use, as numbers |

Every ingress peer names at least one of `ports` and `udpPorts`; a peer with neither is refused at
render time, because admitting every port is never an ingress intent (the egress side keeps that shape
for its internet rule).

The nineteen namespaces added on 2026-12-15 admit only what the cluster calls them for:

| Namespace | Ingress allows |
|---|---|
| `ashudev`, `ashuvidz` | Traefik on the nginx container's 8080. |
| `backup` | nothing; the restic and verifier jobs accept no connection. |
| `dashy` | Traefik on 8080. |
| `default` | nothing; the provisioner has no Service and accepts no connection. |
| `docs` | Traefik on 8080; the builder job accepts nothing. |
| `gpu-operator` | Prometheus on the operator's 8080 and the DCGM exporter's 9400; the NFD pods coordinate through the API server. |
| `koillection` | Traefik on 80. |
| `litellm` | Traefik and Prometheus on 4000 for the gateway pod. |
| `kube-node-lease`, `kube-public` | nothing; no pod runs there today and the floor is ready for one. |
| `kube-system` | per pod: CoreDNS on 53 TCP and UDP from every pod in every namespace, and Prometheus on 9153; metrics-server on 10250 from the three control-plane nodes' flannel addresses (`10.42.2.0`, `10.42.3.0`, `10.42.4.0`), the SNAT source a node-originated Service call has; Traefik on its public entry points (8000, 8443, 25565, 22000 TCP and UDP, 21027 UDP) from any source and on 9100 from Prometheus; `svclb-traefik` on its six hostPorts from any source. |
| `minecraft` | Traefik on 25565, Prometheus on the mc-monitor sidecar's 8080, and the `backup` nodes-streaming pod on RCON 25575. RCON has no LAN ipBlock peer: it is cluster-only and reached through `kubectl port-forward` from an admin session. |
| `monitoring` | per pod: Traefik to Prometheus (9090), Grafana (3000) and Loki (3100); Prometheus to Grafana (3000), Loki (3100), Fluent Bit (2020), kube-state-metrics (8080), and the exporters (9115, 49090, 9617, 9100, 9902); Grafana to Prometheus, Loki and the alert relay (8080); Fluent Bit to Loki (3100); Loki to its own memberlist port 7946 TCP/UDP (its single replica joins its own Service name; loopback needs no policy). Every exporter therefore admits only Prometheus; the alert relay admits only Grafana. |
| `n8n` | Traefik and Prometheus on 5678. |
| `news` | Traefik on 80. |
| `renovate` | nothing; both CronJobs accept no connection. |
| `syncthing` | Traefik on 8384 (web UI), 22000 TCP (sync), and 22000 and 21027 UDP (sync and discovery). |
| `system-upgrade` | nothing; the controller and its Jobs accept no connection. |
| `thelounge` | Traefik on 9000. |

Application consumers in another namespace name that namespace and no pod, because their pod labels come
from upstream charts and move on upgrade. Inside `media-stack` every caller names its own pod, because
those charts are the repository's and the label is part of them. The infrastructure callers — Traefik,
Prometheus, and the two alert-relay pods — name their pod too, since `kube-system` and `monitoring`
hold far more than one workload. The two relay pods are the exception to the namespace rule among
application consumers because they are the only ones that reach the board directly instead of through
Traefik, and because a label on a per-run CronJob pod is the only handle the policy has on it.

The egress side is the same file, under `egress:`, and the same namespace, podSelector and cidr
shapes. Its own keys are: a `cidr` may be any range (the internet is one, so the ingress side's
`/32`-only rule does not apply), and a `cidr` peer takes `except` — the ranges inside it to refuse,
which is how "the internet but not the cluster and not the LAN" is written. `ports` are TCP and
`udpPorts` are UDP; a peer that names neither opens every port, which the internet rule and the two
cluster-wide readers (Traefik and Prometheus) use.

`egress.allow[].to[]` takes:

| Key | Meaning |
|---|---|
| `namespace` | a pod in that namespace, matched through `kubernetes.io/metadata.name`; omit it for this namespace |
| `podSelector` | narrow to these pod labels; with `namespace` it names one pod of another namespace |
| `cidr` | an address or range, rendered as `ipBlock`; takes no `namespace` and no `podSelector` |
| `except` | a list of CIDRs inside a `cidr` peer to refuse |
| `ports` | the TCP ports that peer may use, as numbers |
| `udpPorts` | the UDP ports that peer may use, as numbers |

What each namespace allows outbound, and why:

| Namespace | Egress allows |
|---|---|
| `ashudev` | HTTPS 443 to GitHub for the git sidecar's clone and refresh; the nginx container shares the pod. |
| `ashuvidz` | HTTPS 443 to GitHub for the git sidecar's clone and refresh; the nginx container shares the pod. |
| `backup` | HTTPS 443 to the OVH and Scaleway object stores for every restic job; the NFS server on `192.168.1.41:2049` for the nfs stream's mounts; and the API server in both shapes for `backup-verify`, which reads Nodes and ETCDSnapshotFile objects. |
| `dashy` | nothing beyond DNS: `statusCheck` is off and the icons are fetched by the visitor's browser. |
| `databases` | the three pods that speak to PostgreSQL — `pgadmin`, the bootstrap Job, the nightly dump. The instance initiates nothing, so it has no entry. |
| `default` | the API server in both shapes for the local-path provisioner, which watches PVCs and creates PVs; helper pods keep DNS alone. |
| `docs` | HTTPS 443 to GitHub for the builder CronJob, selected by its `app.kubernetes.io/component: builder` label; the nginx pod keeps DNS alone. |
| `filebrowser` | the NFS server on `192.168.1.41:2049` (every claim is mounted with `nfsvers=4.2`, so there is no portmapper), and the OIDC provider on Traefik's LAN address — OIDC is the only login, so the provider is load-bearing. |
| `gpu-operator` | the API server in both shapes for every pod in the namespace: the operator, NFD, GFD, mig-manager, the validator and the toolkit/DCGM/device-plugin readers all reconcile against it. Device and kubelet traffic use host-mounted Unix sockets, not the network. |
| `koillection` | PostgreSQL in `databases`, and the NFS server on `192.168.1.41:2049` for its `stash-nfs` uploads claim. Its gate is Traefik's, not an app-level OIDC hop. |
| `litellm` | The gateway reaches PostgreSQL in `databases`, the model providers on HTTPS 443 short of the cluster and the LAN, and authentik's OIDC endpoints through Traefik's LAN address (`192.168.1.46:443`, the `svclb-traefik` pod and the Traefik pod). |
| `kube-node-lease` | nothing beyond DNS; no workload runs here today and the floor is in place for one added later. |
| `kube-public` | nothing beyond DNS; no workload runs here today and the floor is in place for one added later. |
| `kube-system` | per pod: CoreDNS to the API server and the two edge Pi-holes on 53; metrics-server to the API server and every kubelet on 10250; Traefik to the API server, the pod and Service ranges it routes to, the NFS server holding `acme.json`, and the internet on 53/443 for OVH, ACME and DNS-01 propagation; `svclb-traefik` to the four node addresses on its six NodePorts; the traefik-nfs provisioner to the API and the NFS server; the provider canary to the API server. |
| `media-stack` | the reverse of the ingress matrix, so each consumer may open the peer it calls; DNS; NFS; Traefik's LAN address for OIDC; the API for the five NFS provisioners; and one internet rule `0.0.0.0/0` with the pod CIDR, the Service CIDR and `192.168.1.0/24` in `except`. The internet rule is broad because the torrent client needs arbitrary ports and no file in git can enumerate every indexer and metadata provider; it stops short of the API server and every pod the namespace did not name. |
| `minecraft` | HTTPS 443 to Mojang's session servers, Paper and the pinned plugin URLs, short of the cluster and the LAN. |
| `monitoring` | per pod: Prometheus to the pod and Service ranges it scrapes, the node addresses on kubelet/API/node-exporter ports and the static edge targets; blackbox to DNS4EU and Pi-hole on 53 and the public internet on 53/80/443; Grafana to Prometheus, Loki, alert-relay, the OIDC provider and the internet on 443 for Discord; alert-relay and its lifecycle job to Vikunja on 3456; Fluent Bit to the API and Loki; Loki to its own memberlist and gRPC; kube-state-metrics to the API; mktxp to the two switches on 8728; pihole-exporter to the two Pi-holes on 443. Node-exporter, smartctl and snapraid-exporter keep DNS alone. |
| `n8n` | HTTP and HTTPS on the internet (80/443) for workflow nodes, short of the cluster and the LAN; its SQLite database is local. |
| `news` | HTTP and HTTPS on the internet (80/443) for feed fetching, plus the OIDC provider through Traefik's three shapes. |
| `renovate` | HTTPS 443 to GitHub, package registries and container registries for the nightly run and the token-expiry check, short of the cluster and the LAN. |
| `security` | the LAPI clients in the namespace — the agents and AppSec on the API, Prometheus scraping the metrics listeners, and the exporter reading the API; the agents and AppSec out to the CrowdSec hub on 443, which the image's entrypoint fetches on every start; the LAPI out to CAPI and the hub on 443, short of the cluster and the LAN; the exporter and the guard CronJob to the API server; the exporter also to authentik. The card that added the fence (#700) names this namespace first: it holds the bouncer key and the LAPI's machine identity. |
| `syncthing` | Syncthing to devices on 22000 TCP/UDP and local discovery on 21027 UDP (the LAN is allowed, the cluster is not), global discovery and relays on HTTPS 443 (cluster and LAN excluded), the NFS server on `192.168.1.41:2049`; the nfs-syncthing provisioner to the API server and the NFS server. |
| `system-upgrade` | the API server in both shapes and HTTPS 443 to `update.k3s.io`, GitHub and the k3s release endpoints for the controller and its per-node Jobs, short of the cluster and the LAN. |
| `thelounge` | the authentik LDAP outpost on 3389, and IRC networks on the internet on 443, 6667, 6697, 7000 and 9999, short of the cluster and the LAN. |
| `vikunja` | PostgreSQL, and the OIDC provider on Traefik's LAN address — that is where `authentik.kub.home.ashudev.com` resolves. |

The provisioners are the egress entry most likely to be forgotten: they watch PVCs through the API and
create PVs, so a fence without the API stops provisioning quietly and leaves a new claim `Pending`.
The API Service is `10.43.0.1:443` and its endpoints are the three control-plane nodes on `6443`, so
the peer names both — a NetworkPolicy engine may match the packet before or after the Service DNAT.
The `security` exporter has the same API need, for reading routes and privileged workloads, and so
does the `crowdsec-agent-guard` CronJob, which runs `kubectl` every five minutes to clear an agent
stuck in its registration trap.

The OIDC provider needs the same care for the opposite reason. `authentik.kub.home.ashudev.com`
resolves to the cluster address `192.168.1.46`, but that address is a K3s ServiceLB: an
`svclb-traefik` pod runs on every node with a `443` hostPort, and the hostPort or Service DNAT
rewrites the destination before the egress policy sees the packet, to the `svclb` pod or to the
Traefik pod on its own target ports. A peer on the `192.168.1.46` `cidr` alone renders, reads
correctly, and is refused — measured 2026-12-11 when the security exporter's authentik poll started
failing the second the floor landed. Every OIDC allow therefore names all three shapes: the node
address (the pre-DNAT path), the `svclb-traefik` pod (`svccontroller.k3s.cattle.io/svcname:
traefik`) on `443`, and the Traefik pod (`app.kubernetes.io/name: traefik`) on `8000` and `8443`.

## Adding a consumer

A new caller needs two entries, not one: the provider's `accept` opens the port it answers on, and
the caller's `egress.allow` opens the same peer in the other direction. A caller with no egress entry
is refused as surely as a provider with no accept entry — the floor is on both sides.

1. Add the peer to the right `values/<namespace>.yaml` — `accept` for the provider, `egress.allow`
   for the caller.
2. `helm template test cluster/helm/platform/network-policy -n <namespace> -f cluster/helm/platform/network-policy/values/<namespace>.yaml`
3. Commit, let ArgoCD see it, then sync that one Application. Pruning is on for this chart, so a rule
   removed from values leaves the cluster instead of surviving its justification.

## What the first sync proved

The question was whether this K3s enforces a `NetworkPolicy` peer at all — two measurements said no:

- **2026-11-13, on K3s 1.31.14.** A policy selecting the PostgreSQL pod refused every source,
  including the namespaces it named, while the same probe reached the database with no policy at all.
  That is why `databases/postgres` shipped its policy switched off.
- **2026-11-22, same version.** With the Argo CD chart's rule as the only one on the controller, a
  pod in `monitoring` was refused on `8082`; a rule whose peer was an `ipBlock` let it through.
  [The observability page](../../../../docs/observability-conventions.md) records it.

**It works now, on `v1.36.6+k3s1`, and it was the appliance itself that answered.** The three
Applications were synced one at a time on 2026-11-26 from 18:39 UTC. The suite was green — page 200,
`up{namespace="vikunja"}` at `1` — which proves nothing, because an unenforced floor looks exactly
like that. What decided it was a caller nobody had listed: the `monitoring` namespace holds the alert
relay, which opens a card by talking to `vikunja.vikunja.svc.cluster.local:3456` **directly**, not
through Traefik. Its lifecycle CronJob ran one minute after the sync, died, retried twice and failed
with `BackoffLimitExceeded`; the next night's run printed the error:

```
urllib.error.URLError: <urlopen error [Errno 111] Connection refused>
```

`Connection refused` is a policy drop, not a missing route or a dead service — the pod was running and
the name resolved. So the floor holds, a `namespaceSelector` peer translates, and both directions of a
rule are live. The relay and its CronJob are now in `values/vikunja.yaml`.

## The `ipBlock` shape, measured directly

`values/security.yaml` peers the firewall bouncer through a `/32`, so the `ipBlock` shape has to
translate as well as the selector one, and the bouncer's own evidence arrived through a crash-loop
rather than a probe. A direct A/B on 2026-12-10 settled it, in `default` and with throwaway pods only:

```bash
# target pod on 10.42.2.64 listening on 8080; one allow whose ipBlock is 10.42.2.65/32
allowed: OPEN     # nc -z from 10.42.2.65, the address in the ipBlock
refused: DENIED   # nc -z from 10.42.2.66, the next pod in the same /24
# no policy at all: OPEN from both
```

So an `ipBlock` peer is translated, and the floor drops what it does not name. The `/32` the
template enforces is this chart's own rule, not an engine limit: the second pod, in the target's own
`/24`, was refused, and that is exactly the reach a wider block would hand out. The one broader shape
is `allSources`, which renders `0.0.0.0/0` explicitly and is reserved for Traefik's public entry
points and its ServiceLB pods; `cidr` itself still refuses every range.

## The checks, for the next namespace

```bash
# 1. the floor holds: a pod that is not on the allow list cannot reach the Service
kubectl -n default run np-probe --rm -it --restart=Never --image=busybox:1.36.1 -- \
  sh -c 'nc -w 5 -z <svc>.<namespace>.svc <port> && echo OPEN || echo DENIED'
# expect: DENIED — a timeout or a refusal. "OPEN" means the floor is not enforced.

# 2. the allow holds: the route still answers through Traefik
curl -s -o /dev/null -w '%{http_code}\n' \
  --cacert ~/.config/secrets/kub-local/local-ca.pem https://<host>/

# 3. every scrape survives
source ~/.config/secrets/homelab.env
curl -sG --cacert ~/.config/secrets/kub-local/local-ca.pem \
  -u "ops:$PROMETHEUS_AUTH_PASSWORD" https://prometheus.kub.internal/api/v1/query \
  --data-urlencode 'query=up{namespace="<namespace>"}'
# expect: one result per exporter, value "1"
```

| Result | Reading |
|---|---|
| 1 DENIED, 2 and 3 fine | the namespace is fenced and its allows are right |
| 1 OPEN | nothing is enforced — delete the Application and stop |
| 1 DENIED, 2 refuses | the allow is missing a caller, not broken: find who serves that route |
| 3 drops alone | the `monitoring` peer is wrong, on the exporter's port |

**For `security`, check 3 is not the proof.** `up{namespace="security"}` at `1` says every scrape got
through; it says nothing about whether AppSec inspected a request, and a floor that forgot the
Traefik peer reads exactly the same in all three checks — the page answers and the scrape is green.
What settles it is a request through the guarded authentik route that the WAF should read, plus the
LAPI's alert list for `crowdsec-appsec-outofband`. The alert that makes a dead AppSec visible is
card #1239, still in `Backlog`.

A `kubectl` probe from the LAN or a node is the one thing that cannot answer: it runs as the node, not
as a pod, so a NetworkPolicy does not apply to it and it reports `OPEN` whether or not the floor works.

## Proving the egress fence

The ingress checks above do not answer for egress, and the fence has two sides. Both are probed from
a pod in the namespace, carrying the caller's labels:

- **The allow holds.** The pod reaches the peer its values file names, on the port it names: the
  board's database, the LAPI, the NFS server, the provisioner's API. A refused allow shows in the
  application's log, not on a page, so probe the peer itself. `up{namespace="<namespace>"}` stays at
  `1` for every exporter; the scrape crosses the fence from `monitoring`, and a missing DNS allow takes
  the whole namespace down.
- **The floor holds.** The same pod is refused an address the values file does not name — a Service in
  another fenced namespace, and the API server on `10.43.0.1:443`. For `media-stack` that is what the
  `except` list buys: `10.42.0.0/16` and `10.43.0.0/16` must be refused while an internet address is
  accepted.

A `kubectl` probe from a node does not answer here either: egress is enforced on the pod, so the probe
has to run inside one. The trap mirrors the ingress one: a missing ingress allow breaks a page someone
notices, while a missing egress allow breaks a caller that acts on an event — the nightly provisioner,
the CAPI pull, the dump — and the first symptom is a claim that stays `Pending` or a ban list that
stops growing. Grep the repository for the Service name before calling an `egress.allow` list
complete.

## What the egress fence does not remove

The fence is an allowlist of addresses and ports, and four things are outside what that shape can do:

- **An internet rule is itself an exfil channel.** CAPI, the CrowdSec hub and the media indexers live
  on CDNs with no address git can enumerate, so `security`'s LAPI and the whole `media-stack` namespace
  allow `0.0.0.0/0` once the pod CIDR, the Service CIDR and `192.168.1.0/24` are excluded. A
  compromised pod there can still hand a secret to an arbitrary address on 443. What the fence buys is
  the rest: no path to the API server, no path to a pod the values file did not name, and for the
  agents and AppSec no path out at all beyond their named peers.
- **Traefik's LAN address is every route.** A policy filters addresses, not Host headers, so a pod
  allowed `192.168.1.46:443` can request any hostname Traefik serves, a `lan-only` route included if
  the middleware admits a pod source. The per-pod matrix inside a namespace is undercut through that
  hop; the control there is the middleware, not this chart.
- **DNS is a low-bandwidth channel.** The chart-owned allow opens 53 to kube-dns for every pod, and a
  compromised pod can encode a secret in a query. A fence short of a DNS proxy cannot close it.
- **Plex's LAN discovery stops.** GDM and DLNA use UDP 32410–32414 and 1900 to the LAN, which the
  `192.168.1.0/24` exception in `media-internet` refuses. Streams still play because clients initiate
  the connection; local discovery is what goes quiet. pgAdmin's update check is refused too, which is
  cosmetic.

## `media-stack`, applied and walked on 2026-11-26

The namespace went last, at 18:55 UTC, once the three floors before it had proven the engine. The three
checks above are not enough for it: a missed allow breaks one caller at its next run rather than at a
page load, so every pair in its values file was walked instead of sampled.

| Check | What it proves | Result |
|---|---|---|
| `nc` from a pod in `default` to six Services, `vikunja` among them as the control | the floor | six refused |
| the 51 pairs whose caller lives in the namespace, each resolved to its running pod and probed on its Service | the allows | 51 accepted — the `qbittorrent` one only through the ClusterIP its `hostAlias` names, because that pod resolves with public DNS |
| a throwaway pod carrying `app.kubernetes.io/name=recyclarr`, because that caller is a completed Job | the `recyclarr` allow | four *arrs accepted; a pod that has just started is refused for its first second |
| `indexer/test` and `downloadclient/test` through Radarr's and Sonarr's own APIs | the *arr to Prowlarr and *arr to qBittorrent hops, not just the socket | Radarr 13 of 14 indexers, Sonarr 13 of 15, the failures upstream `429`s; qBittorrent accepted by both |
| `up{namespace="media-stack"}` | the `monitoring` peer, per exporter | 10 of 10 at `1` |
| every routed hostname of the namespace | the `kube-system/traefik` peer | 16 answers, each the app's own status code |
| seven pairs the matrix does not carry, `bazarr` to `qbittorrent` and `radarr` to `plex` among them | nothing extra gets in | seven refused |

No pod restarted and no readiness probe failed across the sync, and no application log holds a
connection error from it.

Two things cost time in the probing, and both read as a denial when they are not:

- `busybox` `nc` takes the host and the port as two arguments. `host:port` prints `nc: missing port
  number` and exits non-zero. The images differ — `busybox` in some, `netcat-openbsd` in others — so one
  one-liner is not portable across the namespace; split the arguments.
- `qbittorrent` runs with `dnsPolicy: None` and public resolvers, so `cross-seed.media-stack.svc` does
  not resolve in its pod. It reaches the Service through the `hostAlias` the chart sets there, and a
  probe of that ClusterIP is the one that answers.

**The lesson the miss cost, and it is the point of this section:** a green suite proves the allows that
exist, not the ones that should. The callers most likely to be forgotten are the ones that act on an
event — an alert, a nightly job — because they are silent until the moment they are needed. Grep the
repository for the Service name and for the hostname, and read the CronJobs, before calling a values
file complete.

