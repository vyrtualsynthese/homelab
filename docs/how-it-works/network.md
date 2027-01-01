# How traffic reaches an application

> **In one line.** Every web request lands at Traefik on the cluster address the house router forwards
> to, and the route then decides whether it may come in, who has to sign in, and which certificate
> answers.
>
> **Use it when** you are adding a route, an app answers `403` or serves the wrong certificate, or you
> need to know whether a hostname is reachable from outside · **Verified** 2026-12-16 ·
> **Kind:** explanation
>
> **Sources** `cluster/helm/**/templates/*.yaml`, `cluster/argocd/projects/**/*.yaml`,
> `cluster/infrastructure/traefik/`, `cluster/infrastructure/coredns/`,
> `cluster/helm/platform/network-policy/`, `ansible/roles/resolver/`,
> `ansible/inventory/hosts.yml`, `hack/check_host_addresses.py`,
> `ansible/playbooks/templates/runners/unbound.conf`, `hack/check_exposure.py`,
> `docs/how-it-works/minecraft.md`,
> [the DNS4EU record](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-27-public-dns-is-dns4eu-unfiltered.md), and the router's own
> rules in [the Livebox record](../audit/livebox-2026-11-26.md)

## How a request arrives

Traefik is the only door for HTTP and HTTPS on the cluster's names — the two edge Pis are the one
exception, and it is written down [below](#the-edge-pis-are-the-one-exception). It runs as a
Kubernetes `LoadBalancer` Service in
`kube-system`, with no cloud load balancer behind the name: the house router forwards 80 and 443
(TCP), 25565 (TCP), 22000 (TCP and UDP) and 21027 (UDP) to **one** cluster address, `192.168.1.46`
(`streaming`), which is also what the edge Pi-hole answers for `*.kub.internal`. The 25565 and
22000/21027 entries are Minecraft and Syncthing, which Traefik owns as entry points; the 25565 rule
was narrowed to TCP on 2026-11-26, because the `Service` publishes nothing on UDP. For Minecraft the
`25565/TCP` forward is the chosen direct beta front door for whitelisted players, with no proxy or
tunnel; the application gate, the firewall controls and the outside verification are
[in the Minecraft page](minecraft.md#beta-exposure-the-direct-front-door) and
[the exposure runbook](../runbooks/minecraft-exposure.md).

The router's other two rules are the WireGuard pair, one per Pi: `51821/udp` to `rbp0` and `51822/udp`
to `rbp1`, measured on 2026-12-10. The pair already answers on one address, `192.168.1.9`, which
keepalived moves between the hosts, but the box's forwards have not caught up with it: pointing
`51821` at that address and deleting the `51822` rule is card #1197, still open. The dead `51820` rule
to `rbp1` is deleted. Nothing else is forwarded: the four Plex and DLNA rules the box still
carried are deleted. [The Livebox record](../audit/livebox-2026-11-26.md) is the measured table and
the removals; [`docs/runbooks/edge-vpn-failover.md`](../runbooks/edge-vpn-failover.md) is the pair.
What sits under that door — the two switches, the flat `/24` and each host's own firewall — is
[lan-and-firewall.md](lan-and-firewall.md).

The two hosts agree on who holds that address by VRRP, which is IP protocol 112 and carries no port,
so the firewall rule that lets it through names `proto vrrp` and a source of the other Pi alone.
`ufw allow … port 112 proto udp` matches nothing, and the default deny would leave both hosts
claiming the address.

One pod serves all of that, not one per node. K3s's service load balancer still puts a small proxy pod
on every node, so the other three node addresses answer as well — those packets then cross the LAN to
`streaming`. A second Traefik would change nothing for traffic from outside: one forwarded address is
one entry node. It would also be the failure this page's sibling runbook exists to prevent, since two
routers share one certificate file with no lock
([traefik-release.md](../runbooks/traefik-release.md)).

It routes on one thing: the `Host` header. A route is an `IngressRoute`: a hostname, the
middlewares to run before the request is forwarded, and the Service behind it. Middlewares are where
every gate and redirect lives, which is why a chart's `values.yaml` says more about protection than its
templates do.

```mermaid
flowchart LR
  client["client, LAN or internet"] --> rtr["house router, 80 / 443"]
  rtr --> trf["Traefik in kube-system<br/>matches on Host"]
  trf --> gate["middlewares<br/>lan-only · authentik-forwardauth"]
  gate --> svc[Service] --> pod["application pod"]
```

## Names

`*.kub.internal` is the internal space. The edge Pi-hole answers that whole wildcard with one address,
`192.168.1.46`, and public DNS has no entry, so those names never resolve for an off-LAN client. The
old zone, `*.kub.local`, still resolves to the same address and is answered by one wildcard redirect
in `traefik-gate` until the soak ends; why it moved has its own section below.

The public set is the allowlist in `hack/check_exposure.py`, listed host by host in
[`reference/routes.md`](../reference/routes.md): `plex.kub.home.ashudev.com`,
`seerr.kub.home.ashudev.com`, `ashuvidz.com`, `ashudev.com` with its `www`,
`dashy.ashudev.com`, `filebrowser.kub.home.ashudev.com` and `authentik.kub.home.ashudev.com`.
Nothing else answers the internet ungated.

The awkward middle is the rest of `*.kub.home.ashudev.com`: a real domain, publicly resolvable, which
the Pi-hole overrides to `192.168.1.46` *on the LAN only*. A name under that suffix therefore answers
the internet the moment its route exists, so DNS cannot be the fence, hence the next section.
`kavita.kub.home.ashudev.com` sits right there.

Only the three cluster-served names at the top of `ashudev.com` — `ashudev.com`, `www.ashudev.com`
and `dashy.ashudev.com` — are pinned to `192.168.1.46` on the LAN, by exact `host-record` entries.
Every other name under `ashudev.com` falls through to Unbound and gets its public answer, as
`ci.ashudev.com` does at `178.32.235.143`. A broad `address=/.ashudev.com/` wildcard would capture
those public names and send them to the cluster instead; it must not be used.

## Who answers for a name

Every client on the LAN asks `192.168.1.22` and then `192.168.1.38`, the two edge Pi-holes: that is
the pair the Livebox's DHCP lease hands out, in that order, measured in
[the Livebox record](../audit/livebox-2026-11-26.md#the-dns-the-box-hands-its-clients). Pi-hole
holds the local records and the blocklist, and it forwards everything it does not know to Unbound, the
recursor in the same stack on that host's own loopback (`127.0.0.1#5335`). Unbound walks from the root
servers and validates DNSSEC itself, so no query leaves the house for a public resolver and the
DNS4EU pair the record below names is no longer in the path. Pi-hole is told not to validate as well
(`FTLCONF_dns_dnssec=false`): a second validator in front of the recursor adds latency and a second
trust anchor to keep. Nothing in the house asks Cloudflare, Google or Quad9, and Pi-hole is still the
only filter in the path. One recursor per host, so either Pi answers while the other is down; its
port is published on `127.0.0.1` and no other address, so it cannot be dialled from the LAN.
Two pods carry their own resolvers rather than resolving through the cluster: `qbittorrent`, whose
tracker lookups leave through an AirVPN tunnel and are answered by that tunnel's resolver, `10.4.0.1`,
and `blackbox-exporter`, whose probes must see the public zone rather than Pi-hole's LAN override and
so ask DNS4EU directly. A public resolver beside the Pi-hole on a node is a fault, not a fallback: on
2026-11-26 `nuc0`'s `/etc/resolv.conf` named `1.1.1.1`, and CoreDNS sent about one `*.kub.local` query
in three there instead of to the Pi-hole.

The addresses, the rejections and the cost of being wrong are in
[`2026-11-27-public-dns-is-dns4eu-unfiltered.md`](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-27-public-dns-is-dns4eu-unfiltered.md).
That record still decides every resolver that does leave the house — `blackbox-exporter` and the
VPN tunnel's own resolver — and the edge no longer has one: the recursor replaced the DNS4EU pair on
2026-12-10, so the Pi-holes ask no public resolver at all.

The node's resolver is owned by `ansible/roles/resolver`: netplan names the two Pis and refuses DHCP's
nameservers and its `home` search domain, systemd-resolved keeps its stub listener off, and
`/etc/resolv.conf` is the list that results. The search domain matters past the host, because the
kubelet copies it into every pod's `resolv.conf` beside `options ndots:5`: a pod asking for
`postgres.databases.svc.cluster.local` first tries `postgres.databases.svc.cluster.local.home`, and
CoreDNS forwarded that attempt to a Pi-hole. Over the 24 h to 2026-12-10 the cluster sent the edge
32,899 such `.home` queries out of 55,264; 15,175 of them named a cluster service, the rest a public
name with `.home` glued on. For the pods that inherit a node's file — CoreDNS among them —
`cluster/infrastructure/coredns/custom.yaml` forwards `*.kub.internal` and `*.kub.local` to the same
pair, and answers the whole `.home` suffix with NXDOMAIN, so neither wildcard reaches a resolver that
would answer NXDOMAIN and the search suffix never leaves the cluster.

## Why the internal zone is `kub.internal`

Android 12 and later resolve every name ending in `.local` through mDNS: the query goes to
`224.0.0.251:5353` and never to the DNS server of the Wi-Fi network. AOSP documents that VPN and
mobile-data connections are excluded from that treatment, which is why the same name worked over
WireGuard and timed out on the house Wi-Fi. RFC 6762 reserves `.local` for exactly that use.

`.internal` is reserved for private use by ICANN and is not delegated, so no public resolver answers
it and no client special-cases it. A device resolves it by asking its configured DNS server, which
must be a Pi-hole. The old zone still answers through one wildcard redirect in `traefik-gate` until
the soak ends.

## Three layers that look alike

All three sit on the route and can answer `403`, hence the confusion.

| On the route | What it proves | What it costs |
|---|---|---|
| `lan-only` | the request came from a network we own | nothing; it knows no user |
| `authentik-forwardauth` | a valid authentik session exists | the app never learns who you are |
| OIDC on the app itself | the app holds the identity and shows the username | the app has to support it |

`lan-only` allows `192.168.1.0/24` (the LAN), `10.8.0.0/24` (WireGuard) and `10.42.0.0/16` (pods, so a
server-side OIDC call to a public hostname is not refused by our own wall). Anything else gets `403`
before authentik is asked.

A *forward-auth gate* is a middleware that asks authentik about each request before letting it through;
the app behind it serves everyone who passed, as the same anonymous person. A headers middleware on
its own sets headers, not authentication — a non-public route named with one and no gate is protected
by `lan-only` and no user check.

The order of preference is native OIDC first, then proxy auth where the app is built for it, then the
gate, then `lan-only` alone with the reason written next to it. Per-app detail is in
[reference/sso-applications.md](../reference/sso-applications.md); what the mechanisms are is
[identity.md](identity.md).

## Pod to pod, inside the cluster

Nothing above applies between two pods: Traefik is not involved, no middleware runs, and any Service is
reachable by name from any namespace unless a `NetworkPolicy` says otherwise. Both fences cover all
twenty-five workload namespaces: the first five — `vikunja`, `filebrowser`, `databases` and
`media-stack` since 2026-11-26, `security` since 2026-12-10 — the nineteen that had no policy at
all, which took their egress fence from card #1671 and their ingress floor from card #1618 on
2026-12-15, and `litellm`, which arrived with both floors on 2026-12-15. Those are the application
namespaces `ashudev`, `ashuvidz`, `dashy`, `koillection`, `litellm`, `minecraft`, `n8n`, `news`,
`syncthing` and `thelounge`, plus `monitoring`, `kube-system`, `gpu-operator`, `backup`,
`system-upgrade`, `default`, `docs`, `renovate`, `kube-node-lease` and `kube-public`. `authentik`
already carries its own chart-defined ingress and egress policy; `argocd` keeps its chart-defined
ingress-only policies and has no egress fence from this chart.

`cluster/helm/platform/network-policy` holds both fences for its twenty-five namespaces: a
`default-deny-ingress` that selects every pod of a namespace and one `allow-<consumer>` per caller that
opens exactly the port it uses, plus the egress floor and one `allow-egress-<name>` per pod that needs
to leave. Each namespace has its own Application and values file, so a rollout and a rollback are one
namespace wide. The first five ingress floors were read from their charts — `media-stack` measured
from its running applications on 2026-11-26, because its twenty-one pods call each other on addresses
stored in the applications' own databases rather than in git — and `security` was measured from its
five running pods on 2026-12-10. The nineteen new ingress floors follow the same shape: Traefik
reaches the routed web ports, Prometheus reaches the annotated scrape ports, `kube-system` keeps DNS
open to every pod on 53 TCP and UDP and its public entry points open, and a namespace for a workload
with no listener (`backup`, `renovate`, `system-upgrade`, `default`, `kube-node-lease`, `kube-public`)
admits nothing at all. `litellm` adds Traefik and Prometheus on 4000, and outbound its PostgreSQL
peer, HTTPS 443 to the model providers and authentik's OIDC endpoints through Traefik's LAN address
for the admin UI sign-in. The chart's README holds the per-namespace matrix and the probe.

The egress side names its outbound destinations in the same values file: the chart renders
`default-deny-egress`, one `allow-egress-<name>` per pod that needs to leave, and one namespace-wide
DNS allow the chart owns because a values file must not be able to forget it. The two floors are
separate switches, so egress rolls back by one value without touching an ingress floor that is already
proven. `databases` may reach only its own PostgreSQL, `filebrowser` only the NFS server and the OIDC
provider, `vikunja` only PostgreSQL and the OIDC provider, `security` only the LAPI, AppSec's metrics,
the OIDC provider, CAPI and the hub plus the API server for its exporter and guard CronJob, and
`media-stack` the reverse of its ingress matrix plus DNS, NFS, Traefik's LAN address and one internet
rule that stops short of the pod and Service CIDRs. The newer namespaces follow the same shape: the
application pods reach only their database, NFS export, OIDC provider or the internet ports their
chart names; Prometheus has the pod and Service ranges it scrapes plus the node and edge exporter
targets; Traefik has the pod and Service ranges it routes to, the API server, NFS and 53/443 out for
ACME and OVH; kube-system and gpu-operator name their API, DNS and kubelet peers per workload. The
chart's README holds the per-namespace list and the two-sided probe.

The NAS address is written once, as `nas`'s `ansible_host` in `ansible/inventory/hosts.yml`. Helm
renders each chart without access to that directory, so the NFS server fields, the network policies'
NFS egress rules, CrowdSec's whitelist and the edge firewall's cluster list repeat it as literals;
`hack/check_host_addresses.py` fails the gate when any copy disagrees with the inventory.

**The fence is real, and it was proven the hard way.** The four Applications were synced on
2026-11-26, `media-stack` last, and it is a `NetworkPolicy` engine that enforces, not a tally in git:
one caller nobody had listed — the `monitoring` alert relay, which opens a board card by calling
`vikunja:3456` directly rather than through Traefik — was refused with `Connection refused` the minute
the floor landed, and its allow was added. `media-stack` is where a missing pair would hide longest, so
every one of its 51 pairs was probed from the calling pod and the download path was tested through the
apps' own APIs afterwards; the chart's README holds the checks, the numbers and the story.

## TLS on `kub.internal`

Internal routes set neither `secretName` nor `certResolver`. They fall through to
`kube-system/local-cert`, the default certificate: `*.kub.internal`, with `*.kub.local` beside it in
the SAN until the soak ends, signed by the ashulab internal CA and selected through the `internal-tls`
TLSOption that `traefik-gate` applies. A `web` twin router with the
same host only redirects to it, and carries `lan-only` and nothing else — putting the gate on the
redirect would send a plain-HTTP visitor through authentik and back to plain HTTP.

Clients install the CA root once. Without it a browser warns and can be clicked past; with it the lock
is real. The root, its two backups and the restore drill are
[runbooks/internal-ca.md](../runbooks/internal-ca.md).

### The edge Pis are the one exception

The two Pi-holes serve their own admin surfaces from the host, not through this router. Both now
present per-host leaves from the same internal CA: Pi-hole's panel and API on 443 as
`pihole-rbp0.kub.local` and `pihole-rbp1.kub.local`, and the wg-easy VPN panel on 8443 behind a Caddy
container as `vpn-rbp0.kub.local` and `vpn-rbp1.kub.local`. All four names are mapped by Pi-hole's own
`02-my-wildcard-dns.conf` above its `kub.internal` and `kub.local` wildcards. The leaf is per host on purpose: the shared
`*.kub.internal` key on an edge host would be a key to every internal name.

Neither is a Traefik route, and that is the point: the VPN panel has to open when the cluster is down,
which is also why it signs in with its own account. Nothing on an edge host goes through authentik
since 2026-11-26 ([the record](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-26-edge-pis-local-auth-only.md)): the OIDC client
it once pointed at a provider that never existed. Both panels were plain HTTP on `0.0.0.0:5000`
until 2026-11-26.

`8443` is not among the ports the router forwards — only the list at the top of this page is — so the
panel is reachable from the LAN and not from outside, the same position Pi-hole's own `443` holds.
Pi-hole's panel serves `443` alone: the image default also answered on plain `80`, so the settings
now close `80` and carry an ACL that admits only the LAN, the tunnel and wg-easy's masqueraded panel
address (`FTLCONF_webserver_port=443s`, `FTLCONF_webserver_acl`).

Both hosts run `ufw` with default deny incoming and allow routed. The edge rule set opens 22, 443
and 53 to the LAN, 53 and 443 to the WireGuard tunnel `10.8.0.0/24`, 53 and 443 from the compose
network `172.30.0.0/24`, and 9100, 9323 and 9902 to the four cluster nodes;
`ansible/roles/firewall/vars/main.yml` is the record and `ansible/pi/hosts-pi.sh` applies it. Port
80 is not opened: the panel serves `443` alone, so an `80` rule would filter nothing. The tunnel's
own rules match nothing while wg-easy masquerades a peer's traffic to its container address, so the
`172.30.0.0/24` `53` rules are what let a peer resolve through Pi-hole and its `443` rule what lets a
remote admin open the panel; before 2026-11-27 no rule admitted that source and the query was dropped.
Pi-hole's `443` and the SMART exporter's `9902` are host-network ports and need their rules. The
published container ports on this page — the WireGuard listener and Caddy's `8443` — are DNAT'd before
`INPUT` and are not filtered by `ufw` at all. The SMART exporter was the third until 2026-12-10: moved
to the host network, its `9902` now reaches `INPUT` and is filtered to the cluster nodes like the two
exporters beside it.

## TLS on the public names

Two Let's Encrypt certificates cover every public name.

- One `ashudev.com` certificate carries `ashudev.com`, `*.ashudev.com`, `*.kub.home.ashudev.com` and
  the bare `kub.home.ashudev.com` — a wildcard stands for one label, so it does not cover that one. A wildcard can only be validated by a DNS record (the "DNS-01 challenge",
  proving the domain by writing a value into its zone), so this one goes through the OVH API.
- One `ashuvidz.com` certificate carries the apex and `www`. Its zone has answered from OVH
  nameservers since 2026-11-22, so it is validated through the same API, under the same resolver and
  the same credential as the wildcard; the older TLS challenge on port 443 is no longer used at all.

Only the apex route of each domain asks for a certificate (`tls.certResolver` with `tls.domains`);
every other route is served from the certificate store by SNI. Adding an application under
`ashudev.com` therefore orders nothing. The store, its single resolver and the pruning procedure are
[runbooks/acme-store.md](../runbooks/acme-store.md), and the design is
[the wildcard spec](../superpowers/specs/2026-11-22-traefik-acme-wildcard-design.md).

## API exemptions

An API client sends a key, not a browser session, so it cannot complete a sign-in. A gated chart can
therefore carry `apiBypassMiddlewares: [lan-only]`, which renders a second rule on
`Host(...) && PathPrefix(/api)` at `priority: 100` with the gate removed. Only do this where the API
checks a key itself. `maintainerr` checks none, so its exemption leaves `lan-only` as the only control;
a `basicauth` on that path is how to close it.

## Public exposure

`hack/check_exposure.py` encodes the allowlist above and runs over `helm template` output before a PR.
It fails both ways: a non-public host missing `kube-system-lan-only@kubernetescrd`, and a public host
that carries the gate, since that would make it unreachable. `kavita` has a `certResolver` and a public
name but is not on the allowlist, so its gate is required, not optional.

The full hostname table — app, gate, certificate, public or not — is
[reference/routes.md](../reference/routes.md), the one home for route and gate state. It is rendered
from the Applications' charts. The Traefik dashboard is one of those routes now: its `websecure`
router is rendered from the `traefik` chart's values, and only its `web` twin is outside the table,
applied by hand from `cluster/infrastructure/traefik/dashboard/redirect.yaml`.

The guarantees this arrangement makes, what enforces each one and the command that proves it are
[the security section](../security/README.md).
