# The edge VPN pair: who holds the address, and what happens when it moves

> **In one line.** `rbp0` and `rbp1` run one wg-easy database, and keepalived moves one LAN address
> between them, so a client config dialling `vpn.ashuvidz.com:51821` keeps working when either Pi dies.
>
> **Use it when** a VPN client stops reconnecting, nobody seems to hold `192.168.1.9`, the standby's
> copy of the panel refuses to update, or the router's forward has to be pointed or read back ·
> **Verified** 2026-12-15 for the rendering, the two firewall paths (the name on `rbp0`'s ufw
> 0.36.2, the protocol number in `before.rules` on `rbp1`'s 0.36.1 before its 2026-12-11 reflash)
> and both keepalived paths, with
> the numbers below measured at the shared address; the panel Host was set to `vpn.ashuvidz.com` and
> read back from both copies of the database on 2026-12-10; the public endpoint stays untimed until
> the router's forward lands on it (card #1197) · **Kind:** how-to
>
> **Sources** `ansible/pi/hosts-pi.sh`,
> `ansible/playbooks/templates/runners/keepalived.conf`,
> `ansible/playbooks/templates/runners/wg-vrrp-notify.sh`,
> `ansible/playbooks/templates/runners/wg-easy-running.sh`,
> `ansible/playbooks/templates/runners/wg-snapshot.sh`,
> `ansible/playbooks/templates/runners/wg-sync.sh`,
> `ansible/playbooks/templates/runners/docker-compose.yml`,
> [`pi-reflash.md`](pi-reflash.md),
> [`../reference/alerts.md`](../reference/alerts.md), [`../reference/metrics.md`](../reference/metrics.md),
> [`../agent-access.md`](../agent-access.md)

## The pair

The two edge Pis serve one VPN, not two look-alikes.

| | `rbp0` | `rbp1` |
|---|---|---|
| Role | authority, `MASTER` at priority `150` | standby, `BACKUP` at priority `100` |
| Address | `192.168.1.22` | `192.168.1.38` |
| Panel | `https://vpn-rbp0.kub.local:8443` | `https://vpn-rbp1.kub.local:8443` |
| Tunnel port | `51821` | `51821` |
| Snapshot timer | `wg-vpn-snapshot.timer` | — |
| Pull timer | — | `wg-vpn-sync.timer` |

- **One database.** `rbp0` makes a consistent SQLite copy (`sqlite3 .backup`) of
  `/home/vronteix/dockers/config/wg-easy.db` every minute and leaves it at
  `/var/lib/wg-easy-sync/wg-easy.db`. `rbp1` pulls it over SSH every minute and replaces its own copy
  only when something changed.
- **One Host value.** The panel's Host is `vpn.ashuvidz.com` and its port `51821`, both stored in
  `user_configs_table` in that database. The name resolves to the WAN address, so a profile carries a
  name rather than the address: if the WAN address moves, the zone record changes once and every
  profile that named it follows. The one database means both panels mint the same value. A profile
  already downloaded before this change keeps the address it was made with; a new or re-downloaded one
  carries the name.
- **One address.** keepalived moves `192.168.1.9/24` on `eth0` from `rbp0` to `rbp1` when `rbp0` stops
  advertising. The WireGuard listener is published on `0.0.0.0:51821` by both hosts, so the address
  can arrive after the container starts. **The router does not point at it yet** (measured
  2026-12-10): its `51821/udp` rule goes to `rbp0` and its `51822/udp` rule to `rbp1`, so a client
  that dials the public `51821` still loses its path when `rbp0` dies. Moving the forward and deleting
  the second rule is card #1197, and the procedure is [below](#the-router).
- **One authority.** When the two panels disagree, `rbp0` is right and `rbp1` moves. A change made on
  the standby is refused, never erased silently.

The full reasoning, the alternatives and the rollout order are in
[the design](../superpowers/specs/2026-11-26-edge-vpn-failover-design.md). One decision the first
drill did not bear out is D12's estimate that an idle tunnel comes back in 15–25 s; the measurement
below replaces it.

## Who holds the address

Run these on the Pi you are asking about:

```bash
cat /run/wg-vpn/vrrp.state          # master | backup | fault | stop
ip -4 addr show eth0                # the holder carries 192.168.1.9/24
systemctl status keepalived         # active (running) on both, whatever the state
```

`vrrp.state` is written by keepalived's notify script on every transition, so it is the fast answer.
`ip -4 addr show` is the proof: the state file can say `master` for a few seconds before the address
appears, and it can be stale if the notify script never ran.

From Prometheus, or through a port-forward, the same fact is one series:

```promql
wg_vpn_vrrp_master
```

It is `1` on the holder and `0` on the other host, with the Pi's `instance` label. A missing series
means node-exporter is not reading the textfile directory, not that the address is free. The
expected state is **exactly one** host at `1`. Both at `1` in the same sample is the handover and
not the split brain: each host is scraped once a minute, so the old holder's last sample can still
say `1` while the new holder's first one already does. Both at `1` across several scrapes is the
split brain described below.

## The acceptance test

The test stops keepalived on the holder, which is what a dead Pi does, and times how long a client
takes to come back. Run it from a client that dials `vpn.ashuvidz.com:51821` through the router; a client
on the LAN can use the same address (the router's hairpin works). Until the router's forward has been
moved to `192.168.1.9` (card #1197), a client that dials `192.168.1.9` directly measures the same
handover without the router, one hop shorter.

1. Note the holder and its recovery number before you start. On the holder:

   ```bash
   sudo systemctl stop keepalived
   ```

2. Time a **busy** client — one with a terminal session or traffic flowing — from the stop until it
   answers again. Then time an **idle** client, one that is connected but has sent nothing for a
   while. A busy client comes back on the protocol's retry, 15 s after its data goes unanswered. An
   idle client sends keepalives and nothing else, and a keepalive does not start a handshake: it comes
   back at its next rekey, which the protocol schedules 120 s after the session was established. Its
   delay is therefore set by how long before the move its last handshake fell — anywhere up to
   120 s, and usually the slower of the two numbers.
3. Put the pair back on the authority:

   ```bash
   sudo systemctl start keepalived
   ```

   `preempt_delay 300` means the old holder waits up to five minutes before taking the address back.
   That is the design: a Pi coming out of a reboot must not steal the address from a healthy
   standby. The address staying on the other host for a few minutes is not a fault.
4. Record both numbers here, with the date and the panel's `PersistentKeepalive` value. The target is
   **in use ≤ 15 s**; an idle tunnel has none, because there is nothing waiting on it — the busy
   retry starts the moment something is sent.

| Date | Holder stopped | Busy client | Idle client | Keepalive | Notes |
|---|---|---|---|---|---|
| 2026-12-02 | `keepalived` on `rbp1` | 14.9 s | — | 10 s | client at `192.168.1.9`, `ping` every 0.2 s: the last reply before the silence lands 0.8 s before `systemctl stop` returns, and replies resume 14.9 s after it returns, so the silence is 15.7 s |
| 2026-12-02 | `keepalived` on `rbp0` | — | 62 s | 10 s | the same client, idle: `rbp1` read `master` when checked 40 s after the stop, then the client stayed silent until the rekey 120 s after its previous handshake, which fell 62 s after the stop |
| 2026-12-02 | `wg-easy` on `rbp0` | not measured | not measured | 10 s | the track-script path: the state read `fault` within 12 s, `rbp1` held the address, restarting the panel left `rbp0` in `backup`, and it preempted back at five minutes |

A number outside the target is written down as measured, never rounded to it.

### Measuring it without a device in hand

The 2026-12-02 rows were timed from a throwaway peer, so no phone or laptop had to be borrowed:
mint one on `rbp0`'s panel (`POST /api/client` with `{"name": "failover-test", "expiresAt": null}`),
read its file from `GET /api/client/<id>/configuration`, and delete the peer with
`DELETE /api/client/<id>` when the drill is over. The panel's account is `vronteix`, its password is
`WGEASY_RBP0_PASSWORD`, and `POST /api/auth/password` wants `username`, `password` and `remember`
with it — `admin` is refused. The file runs in any container with `NET_ADMIN` and `wireguard-tools`;
its `Address`, `MTU` and `DNS` lines are `wg-quick`'s, so strip them for `wg setconf`:

```bash
ip link add wg0 type wireguard
wg setconf wg0 <the file, stripped of Address, MTU and DNS>
ip addr add <its Address>/32 dev wg0 && ip link set wg0 up
ip route add 10.8.0.0/24 dev wg0
ping -i 0.2 -D 10.8.0.1        # -D stamps every reply, so the gap is the busy number
wg show wg0 latest-handshakes   # poll it for the idle number
```

Point the peer's `Endpoint` at `192.168.1.9` while the router still forwards elsewhere, and give the
container `--cap-add NET_ADMIN`; nothing on the host changes.

## When the two databases disagree

The pull refuses to overwrite a database that was edited on `rbp1`. The service fails, writes
`wg_vpn_sync_diverged 1`, and names the tables whose rows differ:

```
sync: /home/vronteix/dockers/config/wg-easy.db differs from the stamp at
/var/lib/wg-easy-sync/last-installed; these tables moved:
clients_table
```

The five tables are `interfaces_table`, `clients_table`, `user_configs_table`, `hooks_table` and the
non-session columns of `users_table`. A panel login does not count as an edit: `users_table`'s
`updated_at` column is deliberately excluded.

Decide first, then run one of these:

- **Keep the change.** Apply the same edit in `rbp0`'s panel (for a peer, at the next free tunnel
  address), wait for the next snapshot, then force the copy on `rbp1`.
- **Lose the change.** Force the copy. The standby's edit is what disappears; `rbp0` is untouched.

On `rbp1`, with a checkout of `ansible/` beside the script:

```bash
sudo ~/hosts/pi/hosts-pi.sh vpn-sync rbp1 --force
sudo ~/hosts/pi/hosts-pi.sh verify rbp1
```

`vpn-sync` runs the installed `/usr/local/lib/wg-vpn/wg-sync.sh` with `WG_SYNC_FORCE=1`, so what runs
by hand is what the timer runs a minute later. It stops `wg-easy`, installs the authority's copy,
starts the panel again and writes the new fingerprint to `/var/lib/wg-easy-sync/last-installed`.
The panel restart resets the standby's login sessions: sign in again.

A host that has never installed a copy — a freshly restored one, with no stamp — is refused the same
way. The reflash procedure puts `restore` → `setup` → `vpn-sync --force` → `verify` in that order for
exactly this reason.

A run killed between the swap and its stamp — the unit's 90 s `TimeoutStartSec`, a Ctrl-C, a reboot —
leaves the same refusal with nothing edited here: the database is the authority's, the stamp is the
old one. `--force` is the answer for that case too, once you have checked that the database on this
host is the copy and not an edit.

One run at a time. The script takes `/var/lib/wg-easy-sync/sync.lock` before it fetches, and a second
run waits for the first rather than working beside it: a `vpn-sync --force` typed while the tick is
running does its copy a few seconds later, where exiting quietly would have read as a copy installed.
Without the lock a by-hand `--force` and the minute's tick write the same `incoming.db`, and the tick's
refusal deletes the file the manual run is still reading — which is how the first forced run on `rbp1`
(2026-12-02) ended with "the database … sent could not be read" while the timer's own run reported the
missing stamp. A run that cannot take the lock within 20 s exits 1 and publishes nothing.

A copy that did not move still leaves the Panel to check. The install writes
`/var/lib/wg-easy-sync/last-installed` before it starts the Panel, so a start that failed leaves every
later run with nothing to install, and it would report `wg_vpn_sync_ok 1` over a standby that answers
no tunnel until a failover found it. Such a run now starts `wg-easy` itself, and a start that fails is
published as a failure: the timestamp stays where the last good run left it, and
`EdgeVpnStandbyStale` fires once it is 15 minutes old (the rule then holds ten minutes) instead of the
host reading healthy.

## Before the first `setup` on a Pi

The firewall rule for VRRP has no port. VRRP is IP protocol `112`, and `ufw` takes the protocol by
name; a `112/udp` rule would match nothing and still read as protection. The dry run says which path
this host takes, and changes nothing:

```bash
# on rbp0, allowing the other Pi's advertisements
sudo ufw --dry-run allow from 192.168.1.38 proto vrrp

# on rbp1, the other direction
sudo ufw --dry-run allow from 192.168.1.22 proto vrrp
```

It prints the rule it would add on a build that knows the name. On a build that does not —
`rbp1` ran 22.04 before its 2026-12-11 reflash, and that ufw 0.36.1 has no `vrrp` in its list; the
number `112` is refused by the same check — it prints `ERROR: Unsupported protocol 'vrrp'`, and that
is not a stop: `setup` writes
the same match by number, `-A ufw-before-input -p 112 -s <peer> -j ACCEPT`, into
`/etc/ufw/before.rules` between two marker lines instead, and reloads ufw. `verify` reads that block
as well as the rule list, so a host that lost either one is named. A host whose ufw later learns the
name loses the block on its next `setup`; the rule moves into the list and is not applied twice.

`setup` then writes one rule per peer address in each direction, so an advertisement from a host's
own address can never be accepted as a second master.

Two more checks belong to that first run:

- **The address has to be free.** Before keepalived starts, `192.168.1.9` must belong to nothing: ask
  the box for its device list and look for the address in it, because a lease handed to another device
  gives you two claimants and no way to tell which one the router believes. The pool's bounds are
  read with the service call `DHCPv4.Server.Pool.get` (the object path `DHCPv4.Server.Pool.1.`
  answers `504` on this firmware), so compare the address against its range and the device list.
- **Both halves of the sync key must be in place.** `setup` refuses without its host's half and names
  the file: `/etc/wg-sync/id_ed25519` on `rbp1`, `/var/lib/wg-sync/.ssh/authorized_keys` on `rbp0`.
  On `rbp0`, `verify` reads the line's three options (`restrict`, `command=`, `from=`) back as whole
  tokens, names whichever is missing, and refuses a second key line. `setup` never mints a key. On a
  rebuilt host the reflash procedure's `restore` puts them back from the backup; on a new pair they
  are exchanged by hand.

## Proving the address follows the tunnel

keepalived moves the address for two different reasons: the peer stopped advertising, and this host's
own `vrrp_script` says its panel is gone. The acceptance test above exercises the first. Exercise the
second once, because it is a different code path and a check that silently fails is invisible until
the day it matters:

```bash
# on the holder, with the peer healthy
sudo docker compose -f ~/dockers/docker-compose.yml stop wg-easy
sleep 10
cat /run/wg-vpn/vrrp.state        # backup: the peer took over
sudo docker compose -f ~/dockers/docker-compose.yml start wg-easy
```

Restarting the panel makes this host eligible again, and `preempt_delay 300` keeps it in `backup` for
up to five minutes. It held `backup` for the full five and then took the address back, on
2026-12-02. A host that keeps `master` with its panel stopped is a broken track script, and the
failure is the worst kind: it holds `192.168.1.9` while serving nothing.

Do this with `sudo -n docker stop wg-easy` from an `ansible` SSH session when `vronteix`'s password is
not at hand; it is the same container and the same check.

## The router

The forward table is edited through the Livebox's own sysbus at `http://192.168.1.1/ws`. The login,
the `createContext` call and the headers and session cookie every later call carries are in
[the agent access page](../agent-access.md#the-router-and-the-login-it-takes); do not repeat the
password here.

Two writes, in this order, **after** keepalived holds the address:

1. `Firewall/setPortForwarding` on the existing rule `webui_wireguard0`, changing its destination to
   `192.168.1.9`. Its external port stays `51821/udp`.
2. `Firewall/deletePortForwarding` on `webui_wireguard1` (the `51822` rule). The call needs both `id`
   and `origin`; the rule is not removed with `id` alone.

Then read the table back. This, not the `status 0` answers, is the proof:

```
webui_wireguard0   51821/udp → 192.168.1.9
```

There must be no `webui_wireguard1` row, and no other rule pointing at `192.168.1.22` or
`192.168.1.38`. Applying the first call before keepalived holds `192.168.1.9` points the public port
at an address nothing answers, which is the outage this pair exists to remove.

To undo it, point `webui_wireguard0` back at `192.168.1.22` and recreate a `51822/udp` rule to
`192.168.1.38`. A deleted rule is created again; it does not come back from a backup.

## What this does not cover

- **Sessions do not move with the address.** A client must handshake again, and the number in the
  table above is that cost. The panel login is local to the host that served it: a session on
  `vpn-rbp1` does not become a session on `vpn-rbp0`, and installing a database on the standby ends
  its sessions.
- **The two hosts are not a cluster.** There is no quorum and no shared lock: both can hold
  `192.168.1.9` if the LAN ever lets them answer each other's advertisements, which is the split
  brain. On one switched segment this cannot happen — a host that cannot hear its peer cannot reach
  the router either — but a segmented LAN or a second path between them would need a different
  design. Look for two hosts at `wg_vpn_vrrp_master 1` across several scrapes — one is the handover
  lag described above — before assuming a single holder.
- **Only the shared address is supported.** Both hosts use the same server key, so a LAN client that
  dials a Pi's own address (`192.168.1.22` or `192.168.1.38`) bypasses the pair and gets that host's
  answer. Hand out configs that name `vpn.ashuvidz.com:51821` only.
- **The name is static, not dynamic.** `vpn.ashuvidz.com` resolves to the WAN address through the
  `*.ashuvidz.com` wildcard in `infra-main/dns/ashuvidz.tf`, so a client reaches it from outside and
  through the Pi-holes alike. It is not updated by a lease: if the WAN address moves, that zone record
  is the thing to update.
- **The four alert rules live in Grafana's database, not in git.** They are re-created from
  [`../reference/alerts.md`](../reference/alerts.md), which is the record.
