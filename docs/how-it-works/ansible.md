# The Ansible layer

> **In one line.** `ansible/` gives each machine everything that is not a container: one play applies
> every role in `ansible/roles/` to seven hosts, and `make check` is the command that says whether a
> host still matches what git declares.
>
> **Use it when** you need to know what a host owns outside the cluster, you are preparing a new or
> reflashed machine, or a host and the repository disagree ·
> **Verified** 2027-01-01 · **Kind:** explanation
>
> **Sources** `ansible/playbooks/site.yml`, `ansible/roles/`, `ansible/inventory/hosts.yml`,
> `ansible/Makefile`, `ansible/ansible.cfg`, `ansible/pi/hosts-pi.sh`, `AGENTS.md` §1

## What the layer owns

ArgoCD owns the cluster. A host is not a container: its kernel, its disks, its firewall, its resolver,
its exports and the account an unattended run logs in as live on the machine itself, and no chart
creates them. Those are `ansible/`'s.

The test for whether something belongs here is what a fresh Ubuntu image would not come back with,
and that no chart creates. If it fails that test a role here owns it. K3s itself, the cluster token
and the node labels fail the opposite way: they belong to `cluster/argocd` and `cluster/helm`, so this
layer prepares the host *under* the cluster and stops there.

Seven machines are in scope: the four K3s nodes and the two edge Pis that sit in front of them, which
[the machines](nodes.md) describes, and the OVHcloud VPS `ovh-box-1` outside the house.

| Role | Hosts | What it changes |
|---|---|---|
| `baseline` | all | marks the host as managed from here: writes `HOMELAB_MANAGED=1` into `/etc/profile.d/99-homelab.sh` |
| `automation` | all | creates the `ansible` account, writes the declared SSH keys into it, and gives it the one passwordless sudo rule |
| `accounts` | all, except the human account on `external` | removes the `%admins ALL=(ALL) NOPASSWD: ALL` grant and its group, closes password logins, turns X11 forwarding off, and removes cloud-init's grant for the retired `ubuntu` account |
| `packages` | all | removes what `inventory/host_vars/<host>.yml` names, after resolving each pattern against dpkg |
| `system` | all | one time zone, two kernels kept (the running one and the newest other, marked manual so the autoremove cannot collect the rollback), `apt autoremove --purge`, the `rc` residue purged |
| `firewall` | `cluster`; `external`; the Pis through `pi/hosts-pi.sh` | `ufw`, default deny in, and the ports each host runs opened to the addresses that use them; on `external` rate-limited SSH and the CI web ports 80/443 from anywhere, and forwarding denied |
| `units` | `cluster` | no swap on the nodes, the `failed` state of a unit whose file is gone cleared, the leftover `rc.local` removed, `wait-online` pointed at the interface the host has |
| `resolver` | `cluster` | `/etc/resolv.conf` names the two edge Pi-holes and nothing else, with resolved's stub listener off |
| `disks` | `storage` (`nas`) | the nine data mounts, `nofail` with a 30 s device timeout, so a missing disk cannot stop the host reaching `sshd`; `/` and `/boot/efi` stay strict |
| `union` | `storage` (`nas`) | the mergerfs pool's line in `/etc/fstab` and its two runtime options, `moveonenospc` and `minfreespace` |
| `nfs` | `storage` (`nas`) | the seven exports the cluster mounts, root squashed, `sync` |
| `snapraid` | `storage` (`nas`) | a nightly parity sync from cron, which replaced a runner that needed the Python 2 no supported release ships |
| `traefik_logs` | `streaming` | `/var/log/traefik` owned by Traefik's user, setgid so the file inherits the group, and a rotation rule |
| `crowdsec` | `streaming` | the firewall bouncer (the host half of CrowdSec), pulling the ban list from the cluster's API and reading its key from `~/.config/secrets/homelab.env` |
| `unattended_upgrades` | hosts whose `inventory/host_vars/<host>.yml` declares a blacklist (today `streaming`); `external`, which sets `unattended_upgrades_manage_service` | writes `/etc/apt/apt.conf.d/51unattended-upgrades-local` with the declared package-name regular expressions so unattended-upgrades leaves those packages alone, and installs the packages declared present (`linux-headers-generic` on `streaming`, so DKMS can rebuild for a new kernel). On `external` it also installs `unattended-upgrades`, writes `/etc/apt/apt.conf.d/20auto-upgrades` and keeps the service running, so the public host takes security updates without a session |
| `docker` | `external`, `nas` | on `external`, Docker Engine and the Compose plugin from Docker's apt repository, pinned to the release bands `hosts-pi.sh` uses so unattended-upgrades still takes patch releases only, and `daemon.json` publishes container ports on loopback by default and keeps the bridge IPv4-only; on both hosts a `DOCKER-USER` guard script and its oneshot unit drop outside traffic to published ports and keep containers away from the LAN and the reserved WireGuard tunnel range, re-seeded before dockerd starts and on Docker or ufw unit start/stop |
| `caddy` | `external` | Caddy on 80/443 as the single public reverse proxy, terminating TLS for `ci.ashudev.com`, proxying HTTP to `127.0.0.1:8000` and gRPC (`Content-Type: application/grpc*`) to `127.0.0.1:9000` |
| `woodpecker` | `external`, `nas` | on `external`, the Woodpecker server and its containerised fallback agent in a compose project at `/opt/woodpecker`, SQLite on a Docker volume, the server on loopback `8000` (web) and `9000` (gRPC) only, the agent on the Docker socket with one workflow at a time and normally disabled (`no_schedule`) until enabled by hand during a `nas` outage; on `nas`, the homelab Docker agent (`ci=homelab`, four workflows at once, step cap 6 GiB and four cores) in the same path, connecting out to the public gRPC endpoint over TLS with no published port; both read the secrets file `~/.config/secrets/homelab.env` |

The Woodpecker role is the last one and cannot run without the four host secrets in
`~/.config/secrets/homelab.env`; its assert names them, and `docs/secrets.md` inventories them.

Every role answers for one concern, and a role skips the hosts it does not own by testing its own
group or its declared variables, so the list in `site.yml` never grows into a second inventory.

## One play, one entry point

`playbooks/site.yml` is the only play, and every host takes every role. The order is the dependency,
not taste: `baseline` first, `automation` before `accounts` because `accounts` removes the grant
`automation` replaces, `packages` before `system` because the removals create the orphans `system`
collects, and `disks` before `union` before `nfs` because the exports name paths inside the union.

`inventory/hosts.yml` is the one address list, with five groups: `cluster`, `servers`, `edge`,
`storage` and `external`. A host in two groups references its own entry through a YAML anchor instead
of repeating the address. `inventory/group_vars/` holds the values every host shares and
`inventory/host_vars/` the ones one host declares.

`external` is the OVHcloud VPS and nothing else: a public host gets the baseline, the automation
account, the packages and system roles, the `unattended_upgrades` role (which keeps security updates
enabled there), the `docker`, `caddy` and `woodpecker` roles that run the CI host, and the firewall
role with its own rule set — rate-limited SSH and 80/443 from anywhere for the CI reverse proxy, no
LAN or cluster rule, and forwarding denied rather than allowed. It runs no cluster role,
carries no human account (`human_account_managed: false` in `group_vars/external.yml`), and is not a
bastion: the dedicated tunnel to the house is card #2273 and adds its port there, not here.

Docker publishes container ports on loopback through `daemon.json`, and the `DOCKER-USER` guard unit
is the second half of that rule: it lets containers reach the internet, refuses any route from a
container to the house LAN (`lan_cidr`) or the reserved tunnel range (`wireguard_tunnel_cidr`,
`10.200.0.0/24` until card #2273 owns the tunnel), and drops forwarded traffic that did not enter
through a Docker bridge. A published port bound to `0.0.0.0` therefore reaches that final drop
instead of bypassing `ufw`. The guard is re-seeded by a drop-in before `dockerd` starts, on a Docker
restart (`PartOf` and the guard's own restart), and when the `ufw` unit starts or stops; a direct
`ufw reload` or `ufw reset` flushes the chain and needs `systemctl restart
docker-firewall-guard`. IPv6 is off for the Docker bridge because the house has no IPv6 prefix and
the LAN and tunnel blocks are IPv4 ranges; the guard's v6 chain drops every new forwarded packet so
a future IPv6 bridge cannot skip those blocks. [The Woodpecker CI
runbook](../runbooks/woodpecker-ci.md) is the procedure.

Run everything from `ansible/`:

```bash
make init     # once per laptop: install the collections the roles use
make check    # the drift report: --check --diff, changes nothing
make apply    # converge a host
make lint     # ansible-lint over the whole layer
```

`make init` pins each collection to a range rather than to "latest", because a newer collection can
need a newer ansible-core than the laptop has. `make check` is the rule of the layer: **a host that is
correct prints no `changed`**. A `changed` line is either drift or a task that is not idempotent, and
both are defects to read.

`make check` and `make apply` reach every host, and make refuses `--limit`. To work one host at a
time — which is how the first run of a role that touches a firewall or an export list must be done —
call `ansible-playbook` directly:

```bash
ansible-playbook playbooks/site.yml --check --diff --limit nuc0
ansible-playbook playbooks/site.yml --limit nuc0
```

## The first run on a host is two steps

A host's first run creates the automation account before anything removes the human grant. The layer
removes `%admins ALL=(ALL) NOPASSWD: ALL`, the only passwordless path the human account has, and the
`become` of the run that removes it then asks for a password no unattended run can type: the first
apply of this layer died there with `Missing sudo password`. So the grant moves to one named account,
`ansible`, and that account has to exist first.

```bash
cd ansible
# 1. create the automation account, and touch nothing else
ansible-playbook playbooks/site.yml -e ansible_user=vronteix --limit nuc0 --tags automation
# 2. converge the host as that account; this is the run that removes the human grant
ansible-playbook playbooks/site.yml --limit nuc0
```

Step 1 is the only command in this directory that names the human account, and the only one an agent
cannot run on a host where the grant is already gone: that host needs `-K` and a typed password, so it
is the operator's. A reflashed Pi needs both steps again, because the image has neither account.

`roles/automation` and `roles/accounts` write the same declared list, `trusted_ssh_keys`, into
`ansible`'s and `vronteix`'s `authorized_keys`: one line per laptop, as the whole file, so a key that
is not in the list is removed by the next run. `make adopt` prints the line for the machine you are
on; [Adopting a laptop for Ansible](../runbooks/ansible-laptop-onboarding.md) is the procedure.

The trade — passwordless root for one named identity instead of a group — is
[the automation-account decision](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-24-automation-sudo-account.md).

## The two Pis are in the layer now

Both edge Pis were reflashed and bootstrapped, so they carry the `ansible` account and its one
passwordless grant like the four cluster nodes (measured 2026-12-10: `ansible@192.168.1.22` and
`ansible@192.168.1.38`, `uid 1001`, `(ALL) NOPASSWD: ALL`). `make check` reaches them; an `unreachable`
on a Pi is a host whose reflash has not had step 8 of [Reflashing an edge Pi](../runbooks/pi-reflash.md)
yet, not the normal state. Until that run, use `--limit cluster` for the drift report.

The two halves still divide the work. `roles/automation` creates the account, writes the keys
`trusted_ssh_keys` declares and writes the grant. `pi/hosts-pi.sh` writes that grant when it is absent
— so a restored Pi is not left silently without it — names the file and the missing account in
`verify`, and carries the file in the reflash copy. The SSH and sudo settings are written twice per
Pi, once by `roles/accounts` and once by `pi/hosts-pi.sh`; the test compares the directives, not the
header comment (card #731).

## What the layer deliberately does not do

- **No release upgrade.** Nothing here runs `do-release-upgrade`. Moving a host between Ubuntu
  releases carries a reboot, a rollback and a node drain, and the procedure is
  [Moving Ubuntu to a new LTS](../runbooks/ubuntu-upgrade.md) for the nodes and `ansible/pi/README.md`
  for the Pis.
- **No K3s install, no cluster token, no node labels.** The cluster belongs to `cluster/argocd` and
  `cluster/helm`; this layer is the host under it.
- **No backups.** Those are `cluster/helm/backup`, and [how backups work](backups.md) is the page.
- **No secrets, with one exception.** Every secret is a Kubernetes Secret, listed in
  [Secrets](../secrets.md). The exception is the CrowdSec bouncer key, which the `crowdsec` role reads
  from `~/.config/secrets/homelab.env` and hands to `streaming` without ever being written here. A
  missing file reads as an empty key, so `make check` stops at the role's assert before any host
  changes; `-e crowdsec_bouncer_key=…` overrides it for one run.
- **No `ufw` rule for a published container port.** Docker's DNAT and the CNI's portmap are evaluated
  in NAT and FORWARD, where `ufw`'s INPUT never looks. A published container port is filtered by
  `DOCKER-USER` and the cluster's own policy, not by `ufw`; on `external` the `docker` role's
  `DOCKER-USER` guard is that filter, and `daemon.json` keeps publishes on loopback by default.

## The tools beside the layer

Three scripts in this directory are not roles: `collectors/host-audit.sh` reports what a host actually
is, read-only; `collectors/network-audit.sh` does the same for the two MikroTik switches and the
router; and `switches/switch-change.sh` carries one change onto a switch with an undo armed first. The
two network scripts share their `name=host` target-list parser in `lib/targets.sh`. `ansible/README.MD`
describes each; [Changing a switch](../runbooks/switch-change.md) and
[An account on the switches](../runbooks/switch-access.md) are the two procedures.

## What it replaced

Until 2026-11-24 this directory was not runnable: there was no inventory and no `ansible.cfg` anywhere
in the repository or its history, the Docker repository was pinned to `focal`, and one playbook ran a
full `apt upgrade` on every host at once, which on a three-server etcd cluster is how quorum is
lost. Both old playbooks were deleted. The evidence for each statement is
[the Ansible audit](../audit/ansible-hosts.md), and the work that replaced them is
[the hosts plan](../superpowers/plans/2026-11-24-hosts-stabilise.md).

## Where to look next

- [The machines](nodes.md) — what each host is for, and what a dead node takes with it.
- [The Ansible audit](../audit/ansible-hosts.md) — the layer as it was on 2026-11-10, kept as a record.
- [Adopting a laptop for Ansible](../runbooks/ansible-laptop-onboarding.md) — the key list, and the
  round trip that proves it.
- [GitOps](gitops.md) — the half of the estate this layer deliberately does not touch.
