# CrowdSec: reading the bans, and undoing them

> **In one line.** The agent reads two logs, `/var/log/traefik/access.log` on `streaming` and
> authentik's pod log on `nuc0`; the LAPI holds the decisions on `nas`, and the firewall bouncer
> writes them into `nftables` on `streaming` so a ban covers every forwarded port.
>
> **Use it when** a chatty address is being refused, a legitimate visitor was banned, the sign-in
> page is being hammered, or the `SecurityStackBlind` alert says the stack has stopped seeing
> anything · **Verified** partly: proof 5 ran on 2026-11-27, proofs 1–4 and 6 have not ·
> **Kind:** how-to
>
> **Sources** `cluster/helm/security/crowdsec/values.yaml`, `cluster/helm/authentik/values.yaml`
> (the server's log level), `ansible/roles/crowdsec/tasks/main.yml`,
> `ansible/roles/crowdsec/templates/bouncer.yaml.j2`, `cluster/helm/monitoring/prometheus/values.yaml`

**Status: pending — proof 5 was run on 2026-11-27; proofs 1–4 and 6 have not been run.**

Three pieces do the work. The **agent** reads logs and turns a pattern it recognises into a
**decision** (CrowdSec's instruction to refuse one address for a while). The **LAPI** (CrowdSec's
local API) is the database of decisions and the endpoint every enforcer reads. The **firewall
bouncer** is the host service that turns a decision into a dropped packet. The agent is a DaemonSet
with one pod on each node that writes a log it reads — the router's on `streaming`, authentik's on
`nuc0` — and the bouncer runs on `streaming` because that is where the routing is; the LAPI runs on
`nas` because its SQLite is state, and `nas` is where state is backed up.

## What is where

| Piece | Where | How to look |
|---|---|---|
| Agent | DaemonSet `crowdsec-agent`: one pod on `streaming`, one on `nuc0` | `kubectl -n security logs ds/crowdsec-agent` — add `-c crowdsec-agent` only if the pod ever gains a sidecar |
| LAPI | Deployment `crowdsec-lapi`, node `nas` | `kubectl -n security logs deploy/crowdsec-lapi` |
| What the agent reads | `/var/log/traefik/access.log` on `streaming`, and the authentik pods' CRI files under `/var/log/pods` on `nuc0` | `kubectl -n security exec ds/crowdsec-agent -- cat /etc/crowdsec/acquis.yaml`; `cscli metrics` on the same pod lists the sources it parsed |
| Decisions | LAPI's SQLite, `local-path` claim on `nas` | `kubectl -n security exec deploy/crowdsec-lapi -- cscli decisions list` |
| Whether CAPI is registered, and when it last pulled | the LAPI | `kubectl -n security exec deploy/crowdsec-lapi -- cscli capi status` for the registration; `cs_capi_last_pull_timestamp` in Prometheus for the pull, which reads `0` on a new pod until its first pull — a restart does not cost the identity, only that reading |
| What the blocklist may never insert | `capi_whitelists.yaml`, mounted at `/etc/crowdsec_data/capi_whitelists.yaml` | `kubectl -n security exec deploy/crowdsec-lapi -- cat /etc/crowdsec_data/capi_whitelists.yaml`; the LAPI log's `loaded capi whitelist from …` line says whether the engine read it |
| Bans, as the kernel has them | `nftables` on `streaming`, table `crowdsec` | `nft list set ip crowdsec crowdsec-blacklists` |
| Bouncer | host service on `streaming` | `systemctl status crowdsec-firewall-bouncer` |
| Ban count, and the bouncer's liveness | the bouncer's own listener | `curl -s http://127.0.0.1:60601/metrics \| grep fw_bouncer_banned_ips` |
| The web UI | Deployment `crowdsec-web-ui`, node `nuc0` | `https://crowdsec.kub.internal` — Admins only, reads the LAPI directly, so it works while Grafana does not |

Two ports, and they are not interchangeable: `60601` is the bouncer's own metrics listener, the one
Prometheus scrapes from `nas`; `6060` is the metrics listener inside each pod. The web UI reads the
LAPI's copy through `crowdsec-service:6060` for its Metrics tab, which is why that tab works without
Grafana. The LAPI's API is
`8080`, and the bouncer reaches it at a ClusterIP pinned for it in the chart
(`crowdsec-lapi-host`), not at a NodePort: the NodePort that came first answered on every node's LAN
address, and a registration endpoint every device in the house can reach is a surface that can be
talked into minting a machine. A ClusterIP answers a cluster node's own network namespace — the
bouncer's, on `streaming` — and no host on the LAN. To read the address the bouncer was configured
with: `sudo grep '^api_url' /etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml`.

`kubectl exec` needs the admin kubeconfig; the agent's shells are read-only and answer `403`. The
`cscli` calls below are the operator's. The `nft`, `systemctl`, `tail` and `127.0.0.1:60601`
commands run on `streaming`, not on a laptop; the `kubectl` ones run from a laptop with the admin
kubeconfig. The burst in proof 1 comes from a phone on mobile data; the LAN-side check in proof 2 and
the burst in proof 3 come from a LAN machine.

## The five proofs, run once when each piece was built

1. **A decision is created.** From an address outside the LAN — a phone on mobile data, against
   `https://ashuvidz.com` — request ten paths that do not exist, inside about ten seconds
   (`for i in $(seq 10); do curl -so /dev/null -w '%{http_code} ' https://ashuvidz.com/no-such-$i; done`).
   `crowdsecurity/http-probing` is five 404s with a ten-second leak, so the burst crosses it.
   `cscli decisions list` names the phone's address with that scenario — the rule that recognised
   the pattern. Undo it afterwards with the command below, or the phone stays refused for the
   decision's four hours.
2. **A decision is enforced.** `nft list set ip crowdsec crowdsec-blacklists` holds the address, the
   phone's browser can no longer open the same URL, and the same URL still answers from a LAN
   machine. That pair is what proves the ban is the firewall's and not Traefik's.
3. **A whitelisted address is never decided.** The same burst from `192.168.1.0/24` creates **no**
   decision at all — the whitelist is a postoverflow (a check that runs before a decision exists, so
   nothing is created and then excused). This is the one proof that costs nothing to run and the one
   that matters most.
4. **A restart keeps the bans.** Restart the agent; the `nft` set is unchanged, because the set lives
   in the kernel and the bouncer, not the agent, owns it. Restart the bouncer too: it re-reads the
   LAPI's decisions and rebuilds the same set, which is the half a naive `nft` script would lose.
5. **The blocklist cannot reach the LAN.** Two checks, the filter first, because a list with nothing
   local in it passes the second one for the wrong reason.
   `kubectl -n security logs deploy/crowdsec-lapi | grep 'loaded capi whitelist'` prints
   `loaded capi whitelist from /etc/crowdsec_data/capi_whitelists.yaml: 4 IPs, 4 CIDRs`, with a
   deprecation warning beside it — the key is deprecated upstream, not removed, and it is the only
   control that keeps a blocklist address out of the table. No such line means the file is mounted
   and ignored. Then `cscli decisions list --origin CAPI -o json` names addresses, and none of them
   falls in `192.168.1.0/24`, `10.8.0.0/24`, `10.42.0.0/16` or `10.43.0.0/16` — the LAN, the tunnel,
   the pods and the services; `nft list set ip crowdsec crowdsec-blacklists` holds the same
   addresses and no local one. A decision already in the table is *not* retroactively removed, which
   is why the check reads the list and not a count.

   **2026-11-27 — proved.** `kubectl -n security logs deploy/crowdsec-lapi | grep 'loaded capi
   whitelist'` printed `loaded capi whitelist from /etc/crowdsec_data/capi_whitelists.yaml: 4 IPs,
   4 CIDRs`, with the deprecation warning beside it. The same grep before the config was corrected
   printed nothing, while the first pull had already inserted 15,000 entries unfiltered — which is
   why this line, and not the list, is the check that the file is read at all. The list then answered
   `no guarded address` for all four ranges, and `fw_bouncer_banned_ips{origin="CAPI"}` stood at
   14,653.
6. **A failed sign-in becomes a decision.** From an address outside the LAN — the same mobile-data
   phone — sign in to `https://authentik.kub.home.ashudev.com` six times with the wrong password,
   inside about a minute. Six rather than five: the scenario's bucket holds five and leaks one every
   twenty seconds, and an alert needs one event past a full bucket. Four checks, in order:
   `kubectl -n security get pods -l type=agent -o wide` names the agent pod on `nuc0` (`exec` and
   `logs` against `ds/crowdsec-agent` pick one of the two pods, and only the `nuc0` one carries this
   source); `kubectl -n security exec <that pod> -- cscli metrics` shows the `authentik_*` file
   source under Acquisition with its line count rising, and `firix/authentik-logs` under Parsers;
   `kubectl -n security exec deploy/crowdsec-lapi -- cscli decisions list` names the phone with
   `firix/authentik-bf`; `nft list set ip crowdsec crowdsec-blacklists` on `streaming` holds the
   address. Two things have to be right for any of it to happen, and either one alone keeps it
   silent: authentik's server writes `Created Event` at `INFO` — not at `warning` — and an agent
   runs on the node whose disk holds that line. A wrong password re-renders the form with `200`, so
   the router's access log is not evidence and `crowdsecurity/http-bf` cannot see the attempt. Undo
   the decision with the command below, or the phone stays refused for the decision's four hours.

## When these were last run

Proof 5 was run on 2026-11-27, with its command and its output under it. Proofs 1–4 and 6 have not
been run, so apart from proof 5 nothing above has been observed on this cluster: it is what the code
is meant to do, not a record of a ban. When the others are run, the operator writes one dated line
per proof under the list above with the command and the output it gave, and the shelf row's status
becomes `proved <date>`; in the same commit this opening sentence becomes the dated result, and the
banner's **Verified** and this page's **Status:** line are replaced by that date, so a `proved` shelf
row never sits above a body that still says the proofs were never run. One proof that fails is a fix
to the chart or the role, not a note here.

## Undo a ban

```bash
kubectl -n security exec deploy/crowdsec-lapi -- cscli decisions delete --ip <address>
```

A false positive is the cost of a detector: FileBrowser share links are opened from outside by
people with no account, so a visitor who hammers dead links can trip `http-probing`. Deleting the
decision is enough — the bouncer re-reads the list every ten seconds and the set loses the address
on that pass.

The web UI at `https://crowdsec.kub.internal` does the same deletion with a button, from a phone, and
lists the alert behind the ban. It needs no Grafana: it reads the LAPI directly.

## A sign-in failure is not a ban

authentik blocks a bad sign-in inside the app: its reputation policy counts attempts in its own
database and refuses the attempt after its own threshold. That is a different control from this one,
and only this one reaches the firewall. Three things follow, and they are what to check before
assuming either has fired:

- **Who banned the address.** `cscli decisions list` names the scenario: `firix/authentik-bf` is
  this stack, `origin="CAPI"` is the community blocklist, and anything the app did appears nowhere
  in that list. authentik's own record is its Events table, in the UI, not a `cscli` call.
- **How many attempts it takes.** The scenario is `leaky` with a capacity of 5 and a leak of 20
  seconds, so five failures inside about a hundred seconds fill the bucket and the next one overflows
  it. A person mistyping a password twice does not come close.
- **Who can be banned at all.** Every LAN and WireGuard source is whitelisted before a decision
  exists (proof 3), so a ban from this scenario can only land on a public address. A ban on
  `192.168.1.0/24` would mean the postoverflow is not being read, which is a chart defect and not a
  false positive.

The address in a decision is the one authentik recorded as `client_ip`, which Traefik sets from
`X-Forwarded-For` — the real client, not the router pod. When a mobile phone's address is banned it
usually changes carrier on the next connection, so the ban expires on its own; the undo above is for
the case where it does not.

## Turn the whole layer off

On `streaming`, as root:

```bash
sudo systemctl stop crowdsec-firewall-bouncer
sudo nft flush table ip crowdsec
sudo systemctl disable crowdsec-firewall-bouncer   # only if the chart is being removed too
```

The door is then exactly as it was: nothing is dropped, the router still serves, the log keeps being
written and the LAPI keeps recording decisions — they simply have no enforcer. That is the state to
choose while a false positive is being understood, rather than deleting decisions one at a time.
Re-enable by starting the service again: the bouncer re-reads the current decisions, including any
that accumulated while it was stopped.

## When a rule says the stack is blind

`SecurityStackBlind` fires when no new line reaches the log, when the agent has not parsed one, when
the LAPI is unreachable, or when the bouncer's listener is down. In order:

1. `kubectl -n security get pods` — an `Init:0/1` agent is `wait-for-lapi`, so check the LAPI first.
   Two agent pods are expected, one per node; one missing is the node's file, not the detector.
2. `kubectl -n security logs ds/crowdsec-agent | grep -i 'file\|parse\|acquis'` — a parser that
   matches nothing says so once and then stays quiet.
3. `tail -c 200 /var/log/traefik/access.log` on `streaming` — no recent timestamp means the router
   stopped writing, which is a permission or a rotation problem, not a detector problem. The same
   check on `nuc0` is the authentik half: `kubectl -n authentik logs deploy/authentik-server | tail`
   printing `Created Event` at `INFO` on a failed sign-in is the line the parser reads, and
   `AUTHENTIK_LOG_LEVEL` back at `warning` is what makes it absent.
4. `systemctl status crowdsec-firewall-bouncer` and the `/metrics` curl above.

`SecurityBouncerStalled` is the other shape, and it fires while every check above still looks fine:
the bouncer runs, its listener answers, and its request counter is flat, so the ban set is frozen
while the dashboard reports it healthy. The configuration it reads is
`/etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml` on `streaming`, written by the Ansible role
from `crowdsec_lapi_url` and the `CROWDSEC_BOUNCER_KEY` line of `~/.config/secrets/homelab.env`;
`update_frequency: 10s` is the poll the rule
measures. `kubectl -n security exec deploy/crowdsec-lapi -- cscli bouncers list` names the bouncer's
last poll, and `journalctl -u crowdsec-firewall-bouncer -n 50` on `streaming` says why it stopped —
a stale key answers `403`, and an unreachable LAPI names the address. Re-run the role once the key is
in that file and the handler restarts the service.
