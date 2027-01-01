# The LAN, the switches and each host's firewall

> **In one line.** One flat `192.168.1.0/24` runs from the house router through two layer-2 switches
> to six hosts, and each host's `ufw` admits only the ports its role runs — except for the traffic
> that never reaches it: published container ports and everything between pods.
>
> **Use it when** you are opening a port for an exporter, a connection is refused and you do not know
> which layer refused it, or you need to know what a host actually allows · **Verified** 2026-12-15
> against the repository, whose audit records carry the live measurements · **Kind:** explanation
>
> **Sources** `ansible/roles/firewall/vars/main.yml`, `ansible/roles/firewall/tasks/main.yml`,
> `ansible/roles/firewall/tasks/resolve.yml`, `ansible/inventory/`, `ansible/pi/hosts-pi.sh`,
> [`docs/reference/metrics.md`](../reference/metrics.md),
> [`docs/audit/livebox-2026-11-26.md`](../audit/livebox-2026-11-26.md),
> [`docs/audit/hosts-2026-11-24.md`](../audit/hosts-2026-11-24.md), `ansible/README.MD`

A device in the house asks the router for an address and gets one in `192.168.1.0/24`. From there
nothing else stands between it and any other address on that network: the two switches forward frames
and filter nothing, so the only fences are each host's `ufw` (the host firewall, which decides by port
and source address) and the login of the application behind it.

What sits above this page — Traefik, the routes and the names — is
[network.md](network.md). This page is the layer under it.

## Three boxes

| Box | Address | What it is | What it filters |
|---|---|---|---|
| Livebox 6 (Sagemcom Fast 5670E) | `192.168.1.1` | the router: DHCP, NAT and the port-forward table, plus a guest network on `192.168.144.0/24` | the only device that decides what the internet may reach |
| MikroTik CRS326-24G-2S+ | `192.168.1.11` | 24 copper ports and 2 SFP+ cages; one SFP+ populated with a copper DAC | nothing |
| MikroTik CRS309-1G-8S+ | `192.168.1.43` | 1 copper port and 8 SFP+ cages; four populated, `sfp-sfpplus1` carrying 10G-SR optics | nothing |

Both switches are plain layer 2: one bridge with every port in it, a DHCP client for the management
address, and no VLANs, routes or switch firewall rules. That is the whole reason a rule never lives
on a switch here — there is no place to put one, and no segmented network for it to sit between. The
devices run RouterOS `7.24.7` since 2026-11-26, and the move is
[switch-firmware.md](../runbooks/switch-firmware.md).

The router's DHCP table is the map of the network. On 2026-11-26 it served thirty addresses; eight are
the homelab's own (`.11` and `.43` the switches, `.22` and `.38` the edge Pis, `.27` `nuc0`, `.41`
`nas`, `.46` `streaming`, `.48` `rbp2`), and the rest are televisions, phones, speakers, a printer and
a set of heaters. A flat `/24` shared with a household means any of those devices can attempt any port
on any host; nothing in the network layout refuses it, which is what makes the per-host rule set the
real boundary.

The router is also the whole IPv4 exposure: the internet reaches the house only through its forward
table, five ports to `streaming` plus a WireGuard forward to each edge Pi, and the list itself is
[network.md's first section](network.md#how-a-request-arrives). It forwards neither the wg-easy panel
nor the SMART exporter, so both are LAN-only. There is no IPv6 prefix on the line, so nothing in the
house answers over IPv6 from outside. The rules removed, the 2026-11-26 snapshot and the addresses are
in [the Livebox record](../audit/livebox-2026-11-26.md).

**A change to any of these three boxes is not GitOps.** The router and the switches hold their
configuration on themselves; there is no ArgoCD Application for them, and no file in `cluster/`. The
switches are reached over SSH with an account that may write but not create users
([switch-access.md](../runbooks/switch-access.md)), and a change is carried with an undo armed on the
device first ([switch-change.md](../runbooks/switch-change.md)). The router is reached over its own
API at `192.168.1.1/ws`, and the recipe is
[agent-access.md](../agent-access.md#the-router-and-the-login-it-takes).

## The source sets

A firewall entry names a **source set**, never an address. `ansible/roles/firewall/tasks/resolve.yml`
turns each set into addresses before anything touches `ufw`, and writes one rule per address.

| Set | Addresses | Where the value comes from |
|---|---|---|
| `lan` | `192.168.1.0/24` | `lan_cidr` in `ansible/inventory/group_vars/all.yml`, derived from the first cluster host's address, so the network is written once |
| `nodes` | the four cluster nodes: `nas`, `nuc0`, `streaming`, `rbp2` | the `cluster` group in `ansible/inventory/hosts.yml` |
| `servers` | the three control-plane nodes: `nuc0`, `streaming`, `rbp2` | the `servers` group |
| `vpn` | `10.8.0.0/24` | `vpn_cidrs` in `ansible/inventory/group_vars/edge.yml`, the subnet inside each wg-easy container's `wg0` |
| `panel` | `172.30.0.0/24` | `panel_cidrs`, the compose network on each Pi |
| `peer` | the other edge Pi's address | computed at render time, so a host never admits itself; `hosts-pi.sh` refuses the set when `FIREWALL_HOST` is empty or names no edge host, because the rule would then carry no source at all |

`vpn` and `panel` are both about a WireGuard client, and they are not the same source. A peer's
traffic is masqueraded (rewritten to the container's own address) before it leaves wg-easy, so `ufw`
on the Pi sees `172.30.0.2`, not `10.8.0.x`. The `vpn` rules match nothing today; the `panel` pair is
what gives a remote client a DNS resolver. The measurement and the log line are beside the rule in
`vars/main.yml`.

Because a set becomes one rule per address, the host's own rule list is longer than the file: a
`nodes` entry on a server is four `ufw` rules, and a port opened to both `lan` and `nodes` is five.

## What each host allows

`ansible/roles/firewall` picks a host's rule set from its inventory group, applies it, then sets the
two defaults and enables `ufw`:

- **incoming: deny** — a port that is not in the list is closed;
- **routed: allow** — not a convenience. Pod traffic and pod egress arrive on the forward path, and a
  deny there would take every pod off the network.

The role adds rules and never resets the host, so a rule the file does not declare is left where it
is; `ufw status` is how you find one and the operator decides whether it goes. The full list is
`ansible/roles/firewall/vars/main.yml`, which is the authority this page summarises.

**The four cluster nodes** (`cluster` group):

| Port | Protocol | Source | What uses it |
|---|---|---|---|
| 22 | TCP | `lan` | SSH |
| 6443 | TCP | `lan` | the Kubernetes API, for `kubectl` on the LAN |
| 10250 | TCP | `nodes` | kubelet, read across nodes and by Prometheus |
| 2379 | TCP | `servers` | etcd clients |
| 2380 | TCP | `servers` | etcd peers |
| 8472 | UDP | `nodes` | flannel's VXLAN overlay |
| 9100 | TCP | `nodes` | node-exporter, scraped by a pod that egresses as its node |

The cluster's own **80 and 443 are not in this list**. They are the Traefik `LoadBalancer` service,
which rewrites an arriving packet to the pod before `INPUT` is consulted — the same path a published
container port takes, below — so a `ufw` rule for them would filter nothing.

**`nas`** takes the cluster set plus its exports, for the four nodes only and never for a laptop:

| Port | Protocol | Source | What uses it |
|---|---|---|---|
| 111 | TCP and UDP | `nodes` | `rpcbind`, the NFSv3 path the provisioner does not use |
| 2049 | TCP | `nodes` | NFSv4, everything the cluster mounts |
| 20048 | TCP | `nodes` | NFSv3 `mountd`, kept with 111 |

**The two edge Pis** (`edge` group) get a different set, and `ansible/pi/hosts-pi.sh` writes the same
table because a Pi is reflashed rather than patched; `hack/tests` compares the two records so a change
to one alone fails.

| Port | Protocol | Source | What uses it |
|---|---|---|---|
| 22 | TCP | `lan` | SSH, key only |
| 443 | TCP | `lan` | the Pi-hole panel and API, HTTPS only |
| 53 | TCP and UDP | `lan` | DNS for the house |
| 53 | TCP and UDP | `vpn` | DNS for a client on the tunnel |
| 443 | TCP | `vpn` | the Pi-hole panel from the tunnel, HTTPS only |
| 53 | TCP and UDP | `panel` | DNS for a peer, after wg-easy masquerades it |
| 443 | TCP | `panel` | the Pi-hole panel for a peer, after wg-easy masquerades it |
| 9100 | TCP | `nodes` | node-exporter, scraped from a pod |
| 9323 | TCP | `nodes` | the Docker metrics endpoint `daemon.json` opens on `0.0.0.0` |
| none (`vrrp`) | VRRP | `peer` | keepalived, the protocol both Pis use to share one address |

VRRP is IP protocol 112 and has no port, so that rule names a protocol and a source and carries no
port at all; the reasoning and the log line are in [network.md](network.md#how-a-request-arrives).

Before 2026-11-24 none of this was on: `ufw` was installed and inactive on five hosts, absent on
`streaming`, and the only chains were Docker's and Kubernetes's. The state after the layer ran, and
what the collector read on each host, is
[the hosts record](../audit/hosts-2026-11-24.md#after-the-host-layer-ran).

## What `ufw` never sees

`ufw` filters the `INPUT` chain of the host's own packet filter. Two kinds of traffic are rewritten
before they get there, so a rule for them would read as protection and filter nothing. A third never
reaches the host at all.

**Published container ports.** Docker's DNAT (the port mapping that makes a container's port answer
on the host) and the cluster's port forwarding happen in `NAT` and `FORWARD`, before `INPUT` is
consulted. On the Pis that is 51821/UDP (the WireGuard listener, 51822 on `rbp1`), Caddy's 8443 (the
wg-easy panel) and the smartctl exporter's 9902. On the cluster nodes it is every `NodePort`. The
published ports and the exporter stay reachable whether `ufw` is on or off; filtering them is a
`DOCKER-USER` rule, not a `ufw` one. The comment at the top of `vars/main.yml` says so, because a rule
that is absent reads like an oversight.

**Host-network ports are the opposite case.** A container or process with `network_mode: host` is not
rewritten, so its port reaches `INPUT`. Pi-hole's 443 is one: it serves its panel from the host, so
the edge set carries the rule and a default deny would take the panel, and
`hack/check_pihole_parity.py`, off the LAN. Port 80 is not in the table because the panel no longer
answers on it: `pihole.settings` serves `443` alone and admits only the LAN, the tunnel and wg-easy's
masqueraded panel address through `webserver.acl`. The host-network exporters are the other:
node-exporter's 9100 and Docker's metrics endpoint on 9323, both scraped from `nas`, both silent when
the rule is missing — the target stops answering and nothing on the host errors.

**Traffic between pods.** It is forwarded by the CNI, not addressed to the host, so no `ufw` rule
touches it. What fences it is a `NetworkPolicy`: this chart gives twenty-five namespaces both an
ingress floor and an egress fence, while `authentik` and `argocd` keep the policies their own charts
render (only `argocd` has no egress fence); [network.md](network.md#pod-to-pod-inside-the-cluster)
owns that arrangement. This is also why
`routed` is `allow`: the same default that lets a pod reach the internet is what keeps a `ufw` rule
from becoming an outage.

## How to read a host

The declared state is `vars/main.yml`. A host agreeing with it is the claim to check, and there are
four ways, in the order that costs least:

1. **Render the rules without a host.** `resolve.yml` is the step that pairs each port with each
   address, and it runs in the Ansible layer's own check
   (`hack/tests/test_ansible_layer.py`) with no connection at all. Use it when the question is what
   the file *means*.
2. **Compare a host to the file.** From `ansible/`:

   ```bash
   ansible-playbook playbooks/site.yml --check --diff --limit nuc0
   ```

   A host that matches prints `changed=0`; a firewall task that reports a change names the rule. The
   two Pis answer `unreachable` until they are reflashed with the automation account, so keep the
   report to `--limit cluster` (`ansible/README.MD` has the reason). `make check` is the same run over
   every host.
3. **Read the host's own list.** On the host, `sudo ufw status verbose` prints the rules in force and
   the two defaults, and `sudo ufw show added` prints them in the order they were added, comments
   included. The role never removes a rule, so a rule here that the file does not carry is drift for
   the operator to decide on. On a Pi, `hosts-pi.sh verify <host>` names every difference and exits 1
   when an apply is needed.
4. **Read a device.** The router's forward table is a call to its own API at `192.168.1.1/ws`, whose
   login is [agent-access.md](../agent-access.md#the-router-and-the-login-it-takes). The switches
   answer a read-only export through `ansible/collectors/network-audit.sh`, which needs the `audit`
   account; on 2026-11-25 neither switch had one
   ([switch-access.md](../runbooks/switch-access.md#what-this-page-does-not-cover)).

When a connection is refused, the layer that refused it is the first one that has a say: the router
for an off-LAN client, then the host's `ufw`, then the service behind the port, then the app's own
login. A port that is published by a container or a `NodePort` is never refused by `ufw` — read
*What `ufw` never sees* instead of the host's rules again.

## Where to look next

- [network.md](network.md) — the request path above this layer, the names and the TLS.
- [nodes.md](nodes.md) — which machine is which, and what a dead one takes with it.
- [the hosts record](../audit/hosts-2026-11-24.md) — what the collector measured on each of the six.
- [the Livebox record](../audit/livebox-2026-11-26.md) — the forward table, the WAN address and the
  DHCP leases, read from the box.
