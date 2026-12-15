# CrowdSec: reading the bans, and undoing them

> **In one line.** The agent reads two logs, `/var/log/traefik/access.log` on `streaming` and
> authentik's pod log on `nuc0`; the LAPI holds the decisions on `nas`, and the firewall bouncer
> writes them into `nftables` on `streaming` so a ban covers every forwarded port. A separate AppSec
> component on `nas` inspects the authentik sign-in request itself.
>
> **Use it when** a chatty address is being refused, a legitimate visitor was banned, the sign-in
> page is being hammered, a WAF alert needs reading, or the `SecurityStackBlind` alert says the stack
> has stopped seeing anything · **Verified** partly: proof 5 ran on 2026-11-27 and was re-checked on
> 2026-12-08, then migrated to the centralized allowlist on 2026-12-11, proofs 8 and 9 on 2026-12-10,
> the reboot recovery on 2026-12-05, the `firewall` key rotation on 2026-12-10, and the non-HTTP
> coverage below on 2026-12-12; proofs 1–4, 6, 7 and 10 have not · **Kind:** how-to
>
> **Sources** `cluster/helm/security/crowdsec/values.yaml`, `cluster/helm/authentik/values.yaml`
> (the server's log level), `cluster/helm/platform/traefik/values.yaml` and
> `cluster/helm/platform/traefik/files/plugins/crowdsec-bouncer-traefik-plugin` (the vendored plugin)
> and `cluster/helm/platform/traefik-gate/templates/appsec.yaml` (the middleware),
> `ansible/roles/crowdsec/tasks/main.yml`, `ansible/roles/crowdsec/templates/bouncer.yaml.j2`,
> `cluster/helm/monitoring/prometheus/values.yaml`

**Status: pending — proof 5 was run on 2026-11-27, re-checked on 2026-12-08 and migrated to the
centralized allowlist on 2026-12-11, and proofs 8 and 9 on 2026-12-10; proofs 1–4, 6 and 7 have not
been run. The `firewall` key rotation was run end to end on 2026-12-10; the `traefik` half has
not.**

Four pieces do the work. The **agent** reads logs and turns a pattern it recognises into a
**decision** (CrowdSec's instruction to refuse one address for a while). The **LAPI** (CrowdSec's
local API) is the database of decisions and the endpoint every enforcer reads. The **firewall
bouncer** is the host service that turns a decision into a dropped packet. The **AppSec component**
is a WAF: it looks at the request Traefik sends it, not at the address's behaviour. It refuses a
request that matches a known exploit (the in-band rules) and only alerts on the OWASP Core Rule Set
(CRS, out-of-band). The agent is a DaemonSet
with one pod on each node that writes a log it reads — the router's on `streaming`, authentik's on
`nuc0` — and the bouncer runs on `streaming` because that is where the routing is; the LAPI and
AppSec run on `nas` because the LAPI's SQLite is state, and `nas` is where state is backed up.

## What is where

| Piece | Where | How to look |
|---|---|---|
| Agent | DaemonSet `crowdsec-agent`: one pod on `streaming`, one on `nuc0` | `kubectl -n security logs ds/crowdsec-agent` — add `-c crowdsec-agent` only if the pod ever gains a sidecar |
| LAPI | Deployment `crowdsec-lapi`, node `nas` | `kubectl -n security logs deploy/crowdsec-lapi` |
| AppSec (the WAF) | Deployment `crowdsec-appsec`, node `nas`, Service `crowdsec-appsec-service:7422` | `kubectl -n security logs deploy/crowdsec-appsec`; `cs_features{feature="waf"}` reads `1` on the pod's `/metrics` while it runs |
| What the WAF has seen | the LAPI's alert list: scenario `crowdsec-appsec-outofband` for CRS, `crowdsec/appsec-vpatch` for an in-band block | `kubectl -n security exec deploy/crowdsec-lapi -- cscli alerts list`; the web UI's Alerts tab reads the same list |
| What the agent reads | `/var/log/traefik/access.log` on `streaming`, and the authentik pods' CRI files under `/var/log/pods` on `nuc0` | `kubectl -n security exec ds/crowdsec-agent -- cat /etc/crowdsec/acquis.yaml`; `cscli metrics` on the same pod lists the sources it parsed |
| What it does **not** read | the router's non-HTTP entry points: Minecraft `25565/TCP`, Syncthing `22000` TCP and UDP and `21027/UDP` | `kubectl -n security get configmap acquis-configmap -o yaml` names two file sources and no port; see [the section below](#what-the-agent-does-not-see-the-non-http-ports) |
| Decisions | LAPI's SQLite, `local-path` claim on `nas` | `kubectl -n security exec deploy/crowdsec-lapi -- cscli decisions list` |
| Whether CAPI is registered, and when it last pulled | the LAPI | `kubectl -n security exec deploy/crowdsec-lapi -- cscli capi status` for the registration; `cs_capi_last_pull_timestamp` in Prometheus for the pull, which reads `0` on a new pod until its first pull — a restart does not cost the identity, only that reading, and `SecurityHeartbeatStalled` gives a fresh pod 2.5 h before reading the zero as a missed pull |
| What the blocklist may never insert | the centralized allowlist `homelab-lan`, in the LAPI database | `kubectl -n security exec deploy/crowdsec-lapi -- cscli allowlists inspect homelab-lan`; the eight values are recorded under proof 5 below and pinned by a test |
| The CAPI guard's two numbers | `security-exporter`'s `/metrics`, read from the LAPI | `kubectl -n security exec deploy/security-exporter -- wget -qO- 127.0.0.1:9105/metrics \| grep homelab_crowdsec`; `SecurityCapiLanBan` reads `homelab_crowdsec_capi_guarded_decisions` and `homelab_crowdsec_allowlist_items` |
| Bans, as the kernel has them | `nftables` on `streaming`, table `crowdsec` | `nft list set ip crowdsec crowdsec-blacklists` |
| Bouncer | host service on `streaming` | `systemctl status crowdsec-firewall-bouncer` |
| Ban count, and the bouncer's liveness | the bouncer's own listener | `curl -s http://127.0.0.1:60601/metrics \| grep fw_bouncer_banned_ips` |
| The web UI | Deployment `crowdsec-web-ui`, node `nuc0` | `https://crowdsec.kub.internal` — Admins only, reads the LAPI directly, so it works while Grafana does not |

Two ports, and they are not interchangeable: `60601` is the bouncer's own metrics listener, the one
Prometheus scrapes from `nas`; `6060` is the metrics listener inside each pod. The web UI reads the
LAPI's copy through `crowdsec-service:6060` for its Metrics tab, which is why that tab works without
Grafana. The AppSec listener is `7422`, and only the Traefik plugin calls it; it is a `ClusterIP`, not
a NodePort, so it answers the router and nothing on the LAN. The LAPI's API is
`8080`, and the bouncer reaches it at a ClusterIP pinned for it in the chart
(`crowdsec-lapi-host`), not at a NodePort: the NodePort that came first answered on every node's LAN
address, and a registration endpoint every device in the house can reach is a surface that can be
talked into minting a machine. A ClusterIP answers a cluster node's own network namespace — the
bouncer's, on `streaming` — and no host on the LAN. To read the address the bouncer was configured
with: `sudo grep '^api_url' /etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml`.

The LAPI's SQLite runs with write-ahead logging (`db_config.use_wal: true` in its
`config.yaml.local`), so the 2-hour CAPI pull does not block the decision stream while it replaces
about 15,000 blocklist entries. The web UI's own update check is off (`CONFIG_UPDATES_ENABLED:
"false"`): Renovate owns the image tag, and the namespace has no outbound route to GitHub.

`security` carries an ingress floor since 2026-12-10, applied by the `network-policy-security`
Application; the peers are in `cluster/helm/platform/network-policy/values/security.yaml`. Read that
file first when the WAF stops seeing traffic while every route still answers: the Traefik call to
`7422` and AppSec's own call to the LAPI's `8080` are both on fail-open paths, so a policy that
forgets either leaves no error on the page and no gap in a scrape.

`kubectl exec` needs the admin kubeconfig; the agent's shells are read-only and answer `403`. The `cscli` calls below are the operator's. The `nft`, `systemctl`, `tail` and `127.0.0.1:60601`
commands run on `streaming`, not on a laptop; the `kubectl` ones run from a laptop with the admin
kubeconfig. The burst in proof 1 comes from a phone on mobile data; the LAN-side check in proof 2 and
the burst in proof 3 come from a LAN machine.

## What the agent does not see: the non-HTTP ports

The Livebox forwards four more ports to `192.168.1.46` (`streaming`) beside 80 and 443: `25565/TCP`
for Minecraft, `22000/TCP` and `22000/UDP` for Syncthing, and `21027/UDP` for Syncthing's local
discovery. They are enabled, and they reach Traefik as its `mc`, `sttcp`, `studp` and `stdiscovery`
entry points. Minecraft's Deployment is scaled to `0/0` today (`kubectl -n minecraft get deploy`), so
its forwarded port reaches Traefik and stops there; Syncthing runs. The router rule exists either way,
which is why the boundary is worth stating. The agent does not parse any of them, and this is the
measured boundary, not an oversight to assume:

- **The acquisition names two files.** `/var/log/traefik/access.log` and the authentik pod logs under
  `/var/log/pods`; there is no port, socket or eBPF source. Read it with
  `kubectl -n security get configmap acquis-configmap -o jsonpath='{.data.acquis\.yaml}'` — the same
  two `source: file` blocks the chart's `agent.additionalAcquisition` renders.
- **The router's access log is an HTTP log.** Its JSON fields describe a request (`RequestMethod`,
  `RequestPath`, `DownstreamStatus`, `RouterName`), which is what `crowdsecurity/traefik-logs` parses.
  Over 2026-12-10T23:00Z to 2026-12-12T22:02Z the live file held only `entryPointName` values `web`
  and `websecure`; `grep -o '"entryPointName":"[^"]*"' /var/log/traefik/access.log | sort -u` on
  `streaming` is the check. A Minecraft or Syncthing connection has no HTTP request to describe.
- **Enforcement still covers them.** The nftables bouncer on `streaming` hooks `input` and `forward`,
  so a decision from any source — the access log, the authentik log, or the CAPI blocklist — is
  dropped on `25565`, `22000` and `21027` too. That is why "a ban covers every forwarded port"
  (above, and in [the security page](../security/README.md)) is true: it describes the enforcer, not
  the detector.

What this means for those protocols: a visitor who misbehaves **inside** a Minecraft or Syncthing
connection is never turned into a decision, because nothing reads the connection. Their protection
is protocol-native — Minecraft's `online-mode` and whitelist, Syncthing's device IDs and its own
authentication — plus the shared CAPI blocklist, which drops an address already reported elsewhere
before it reaches them. A public Minecraft client with no HTTP behaviour to judge is therefore
outside this detector's reach; if local detection for those ports is wanted, it is a new parser and
acquisition, and a design of its own.

## GeoIP enrichment and the crawler lists

The LAPI and the agents load the official CrowdSec hub data from
`/var/lib/crowdsec/data`: `GeoLite2-City.mmdb`, `GeoLite2-ASN.mmdb`,
`cloudflare_ips.txt`, `cloudflare_ip6s.txt`, `google_special_crawlers_ipv4.txt`,
`google_special_crawlers_ipv6.txt`, `rdns_seo_bots.txt`, `rdns_seo_bots.regex` and
`ip_seo_bots.txt`. Alerts then carry country, city and ASN, and the `cdn-whitelist` and crawler
postoverflows have the lists to match.

On the LAPI, the `hub-data` init container runs at every pod start. It seeds the config claim from
the image if it is empty, then runs `cscli hub update --with-content` and `cscli hub upgrade`, each
under a 120 s timeout. Every command ends in `|| true`, so a hub outage leaves the LAPI running
without fresh data instead of blocking startup. The files land on the 1 GiB `crowdsec-db-pvc` and
persist across restarts; the downloader refreshes files older than its seven-day shelf life. Each
agent mounts an emptyDir at `/var/lib/crowdsec/data`, so its image entrypoint runs
`cscli hub upgrade || true` at start; the volume is repopulated when the pod is recreated.

Check that the data is loaded by looking for missing-file errors in the LAPI and both agents' start
logs:

```bash
kubectl -n security logs deploy/crowdsec-lapi | grep -E 'GeoLite2|cloudflare_ips|crawlers|seo_bots'
for pod in $(kubectl -n security get pods -l type=agent -o name); do
  kubectl -n security logs "$pod" -c crowdsec-agent | grep -E 'GeoLite2|cloudflare_ips|crawlers|seo_bots'
done
```

No output from either command is the pass. A new local alert carries country/city/ASN in
`cscli alerts list -o json`, and a known Cloudflare or crawler address is matched by the whitelist
instead of being banned.

`cs_features{feature="bot_detection"}` is a separate flag: in CrowdSec v1.8.3 only an AppSec source
with a challenge runtime raises it, so it reads `0` on the LAPI and the agents even with the data
files present. Bans, AppSec, the postoverflow LAN whitelist and the `homelab-lan` allowlist do not
depend on the data files: a missing file loses enrichment and the whitelist match, not the
enforcement path.

## The proofs, run once when each piece was built, and re-run when its config moves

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
   `kubectl -n security exec deploy/crowdsec-lapi -- cscli allowlists inspect homelab-lan` names the
   eight values — the four node addresses and the four ranges. That list is the filter: a blocklist
   address in it never enters the table. The list lives in the LAPI database (`crowdsec.db`), not a
   file on disk, so there is no `loaded capi whitelist` log line any more; the `inspect` output is
   the proof it exists. Then `cscli decisions list --origin CAPI --limit 0 -o json` names addresses,
   and none of them falls in `192.168.1.0/24`, `10.8.0.0/24`, `10.42.0.0/16` or `10.43.0.0/16` — the
   LAN, the tunnel, the pods and the services; `nft list set ip crowdsec crowdsec-blacklists` holds
   the same addresses and no local one. The JSON is a list of alert objects each holding a
   `decisions` array, so flatten it before checking, and `--limit 0` is required (the default is
   100). A decision already in the table is *not* retroactively removed, which is why the check
   reads the list and not a count.

   The allowlist is the git record's subject, not its storage: the eight values are written here,
   and a test fails when they disagree with the postoverflow whitelist in `values.yaml`. A restore of
   `crowdsec-db-pvc` keeps them, because the nightly backup copies `crowdsec.db`; re-create them after
   a rebuild from an empty claim. To change the list, edit the record block here, the `cscli
   allowlists add` command below and the postoverflow whitelist in `values.yaml` together, then
   `cscli allowlists remove homelab-lan <old value>` and `cscli allowlists add homelab-lan <new
   value>` — an entry cannot be added twice — and re-run `inspect`; a test fails when the record and
   the command disagree. If the allowlist was absent during a pull, re-creating it does not clear
   addresses already inserted; delete them with `cscli decisions delete -r <range>` for each of the
   four ranges named above, which is safe because no decision should name them.

   ```yaml
   allowlist: homelab-lan
   description: "never create a decision for the LAN, the tunnel, the pods or a node"
   values:
     - 192.168.1.41
     - 192.168.1.27
     - 192.168.1.46
     - 192.168.1.48
     - 192.168.1.0/24
     - 10.8.0.0/24
     - 10.42.0.0/16
     - 10.43.0.0/16
   ```

   ```bash
   kubectl -n security exec deploy/crowdsec-lapi -- cscli allowlists create homelab-lan \
     -d "never create a decision for the LAN, the tunnel, the pods or a node"
   kubectl -n security exec deploy/crowdsec-lapi -- cscli allowlists add homelab-lan \
     192.168.1.41 192.168.1.27 192.168.1.46 192.168.1.48 \
     192.168.1.0/24 10.8.0.0/24 10.42.0.0/16 10.43.0.0/16 \
     -d "the operator's own network"
   ```

   **The cost, stated.** A listed address never gets a decision, whatever its origin, and its requests
   skip AppSec (the WAF) and bot detection — not only the blocklist insert. This is the accepted trade of
   [the 2026-12-11 decision](../superpowers/specs/2026-12-11-crowdsec-centralized-allowlists-design.md):
   the LAN is already whitelisted from bans, and the WAF's threat model is the public sign-in route
   from outside. The WireGuard tunnel (`10.8.0.0/24`) is inside that bypass too, so a roaming laptop
   is treated as inside the LAN — the wide half of the trade. The postoverflow whitelist stays as the
   source-side control and the address test.

   **2026-11-27 — proved (before the migration).** `kubectl -n security logs deploy/crowdsec-lapi |
   grep 'loaded capi whitelist'` printed `loaded capi whitelist from
   /etc/crowdsec_data/capi_whitelists.yaml: 4 IPs, 4 CIDRs`, with the deprecation warning beside it.
   The same grep before the config was corrected printed nothing, while the first pull had already
   inserted 15,000 entries unfiltered — which is why this line, and not the list, was the check that
   the file was read at all. The list then answered `no guarded address` for all four ranges, and
   `fw_bouncer_banned_ips{origin="CAPI"}` stood at 14,653.

   **2026-12-08 — one week on, still held (before the migration).** The LAPI had been up five days,
   so its startup line was gone to log rotation; a `kubectl -n security rollout restart
   deploy/crowdsec-lapi` re-emitted it and the fresh pod printed `loaded capi whitelist from
   /etc/crowdsec_data/capi_whitelists.yaml: 4 IPs, 4 CIDRs`, then `crowdsecurity/community-blocklist :
   added 15000 entries, deleted 14982 entries`. `cs_features{feature="capi"}` read `1` on the LAPI
   pod, `cs_capi_last_pull_timestamp` advanced every two hours (re-checked over 48 h before the
   restart, and repopulated at the first pull after it), `sum by (origin) (cs_active_decisions)`
   still named `CAPI`, and `cscli decisions list --origin CAPI -o json` held 15,171 addresses with
   none in `192.168.1.0/24`, `10.8.0.0/24`, `10.42.0.0/16` or `10.43.0.0/16`.
   `fw_bouncer_banned_ips{origin="CAPI"}` read 14,555 on the bouncer's `60601` listener. The `nft
   list set` read on `streaming` was not repeated — the host name did not resolve from the laptop —
   but the bouncer's own exported count is scraped from that same process.

   **2026-12-11 — migrated to the allowlist.** `cscli allowlists create homelab-lan` then `cscli
   allowlists add homelab-lan …` reported `added 8 values`; `cscli allowlists inspect homelab-lan`
   listed all eight; `cscli decisions list --origin CAPI --limit 0 -o json` held 15,508 decisions,
   none in the four ranges. The `nft list set` read on `streaming` was not repeated in this pass.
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
7. **The WAF sees the sign-in, and a CRS probe alerts without blocking.** Four checks. First, the
   component:
   `kubectl -n security get pods -l type=appsec` is `Running` and `cs_features{feature="waf"}` reads
   `1` on its `/metrics` (`kubectl -n security exec deploy/crowdsec-appsec -- wget -qO-
   127.0.0.1:6060/metrics | grep 'cs_features.*waf'`; the image is Alpine and has `wget`, not
   `curl`). Second, a benign request keeps its answer:
   `curl -s -o /tmp/a -w '%{http_code}' https://authentik.kub.home.ashudev.com/` returns the same
   status as before the middleware (a `302` to the sign-in flow, not a `403`), and
   `cs_appsec_reqs_total` on the AppSec pod rose. Third, a CRS probe: send one request with a
   path-traversal sequence in the path or query
   (`curl -s -o /dev/null -w '%{http_code}' --path-as-is 'https://authentik.kub.home.ashudev.com/../../etc/passwd'`)
   from a phone on mobile data. CRS is out-of-band, so a request that only CRS matches alerts and is
   not blocked: `cs_appsec_rule_hits{type="outofband"}` rises and `cscli alerts list` names
   `crowdsec-appsec-outofband` with the phone's address. A `403` here is not a CRS block — an in-band
   generic rule matched the same payload, which is proof 8 working; read `cs_appsec_rule_hits` by
   `type` to say which layer answered. Fourth, in a
   browser: the sign-in page renders, a real sign-in succeeds, and a wrong password re-renders the
   form rather than a `403` or a blank page. The fourth is the operator's, because it needs a browser;
   the first three can run from a phone on mobile data.
8. **The in-band rules refuse a known exploit.** Phase two's proof, and the one an operator runs
   after a release that touches the AppSec config. Three checks, run from a phone on mobile data as
   in proof 7. First, the three collections are installed: `kubectl -n security exec deploy/crowdsec-appsec
   -- cscli collections list | grep appsec` names `appsec-crs`, `appsec-virtual-patching` and
   `appsec-generic-rules`, and `cscli appsec-configs list` names `crowdsecurity/appsec-default` and
   `crowdsecurity/crs`. Second, the virtual-patching probe upstream documents is refused:
   `curl -s -o /dev/null -w '%{http_code}' https://authentik.kub.home.ashudev.com/.env` returns
   `403` rather than the app's `404`, and `cs_appsec_rule_hits{type="inband"}` rose on the AppSec
   pod — the `wget` above, with `grep 'cs_appsec_rule_hits.*inband'`. Third, the identity provider is
   still usable: the sign-in page renders, a real sign-in succeeds, and a wrong password re-renders
   the form.
   A `403` is the whole check for one probe: the **`crowdsecurity/appsec-vpatch`** scenario is leaky
   with a capacity of one distinct rule, so the LAPI raises its alert only when two different in-band
   rules match from one address inside a minute. `cscli alerts list` showing nothing after a single
   probe is the designed behaviour, not a failure; to see the alert, read `cscli appsec-rules list`,
   pick two in-band rules, and send a payload for each from the same phone inside a minute. CRS
   remains out-of-band throughout: its config is in the list, and no CRS rule can block on its own.
9. **A dead WAF reaches a person.** The middleware is fail-open, so a stopped component changes
   nothing a visitor sees: no refused request, no error, only the scrape gone. Two dead ends first.
   Scaling the Deployment down is reverted by the `crowdsec` Application's automated self-heal inside
   twenty seconds. A deny-all `NetworkPolicy` stopped working on 2026-12-10, when `security` gained an
   ingress floor: NetworkPolicies are additive, so a second policy cannot take away what the floor
   grants Prometheus on `6060`. Take the scrape away at the pod instead, which nothing reconciles:

   ```bash
   kubectl -n security annotate pod <appsec pod> prometheus.io/port=1 --overwrite
   ```

   Prometheus moves the target to `:1` and `up` reads `0` within a scrape interval; the `cs_features`
   series then expires with the five-minute lookback — a moved target is not staled at once, so allow
   up to five minutes more than the rule's own `for`. `absent(cs_features{feature="waf",type="appsec"})`
   reads `1` when it does, `SecurityStackBlind` goes Pending and fires five minutes later, its
   description naming the crowdsec-appsec component, while
   `https://authentik.kub.home.ashudev.com/` answers `302` the whole time — the silent failure the
   term exists for. Annotate `prometheus.io/port=6060` back; the rule returns to Normal once the next
   scrape succeeds and the next evaluation runs, about two minutes measured.

   **2026-12-10 — proved, twice.** The first run at 00:11Z used an empty-ingress policy, because the
   floor had not landed yet: `crowdsec-appsec` was `1/1 Running` on `nas`, the series was gone and
   `up{namespace="security",pod=~"crowdsec-appsec.*"}` read `0` at 00:12:41Z, and the rule fired at
   00:17:55Z. The second run at 00:20Z, with the floor live, annotated the pod's
   `prometheus.io/port` to `1`: `up` read `0` on `10.42.1.28:1`, the `cs_features` series had expired
   by 00:26:08Z — where the rule was observed Pending, its true start being a moment earlier — and it
   was Alerting by 00:30:22Z. The port was restored at 00:30:25Z and the rule was Normal by 00:32:18Z.
   Both runs answered `302` on the sign-in route throughout. The Security dashboard's *Danger state*
   tile gained the same term in the same change:
   it read `1` with the WAF already dead before that, and `2` while the WAF was dead once the term was
   live.

   **2026-12-10 — proved.** After ArgoCD synced `develop` `992a5909`, `appsec-acquis-config` carried
   `appsec_configs: [crowdsecurity/appsec-default, crowdsecurity/crs]`, and the new pod's log printed
   both configs loading and `Loaded 218 inband rules`. `https://authentik.kub.home.ashudev.com/.env`
   answered `403` while `/` kept its `302`, and
   `cs_appsec_rule_hits{type="inband",rule_name="crowdsecurity/vpatch-env-access"}` read `1` — four
   CRS rules matched the same request out-of-band and blocked nothing. In a browser, the operator
   signed in normally and a wrong password re-rendered the form. `cscli collections list` was not
   read (the session's shell is read-only); the pod log names the same fact.
10. **The CAPI guard reads the live allowlist.** Create the machine once, with an admin kubeconfig
    (the agent's shells answer 403), then prove the exporter reads it:

    ```bash
    LAPI_PW=$(openssl rand -hex 32)
    kubectl -n security exec deploy/crowdsec-lapi -- \
      cscli machines add security-exporter --password "$LAPI_PW" -f /dev/null
    kubectl -n security create secret generic security-exporter-crowdsec \
      --from-literal=machine-password="$LAPI_PW"
    kubectl -n security rollout restart deploy/security-exporter
    ```

    After the next poll (60 s), `kubectl -n security exec deploy/security-exporter -- wget -qO-
    127.0.0.1:9105/metrics | grep homelab_crowdsec` prints
    `homelab_crowdsec_capi_guarded_decisions 0` and
    `homelab_crowdsec_allowlist_items{allowlist="homelab-lan"} 8`. Two failures are easy to confuse:
    no `homelab_crowdsec` family at all means `CROWDSEC_MACHINE_PASSWORD` is empty — the pod logs that
    once at start-up — while a frozen `homelab_security_exporter_last_success_timestamp_seconds`
    means the LAPI read failed, which `SecurityStackBlind` reports ten minutes later. Undo a ban the
    guard catches with `cscli decisions delete --id <id>`, and restore the list with
    `cscli allowlists add homelab-lan <value>`, using the eight values under proof 5.

## When these were last run

Proof 5 was run on 2026-11-27 and re-checked a week later, on 2026-12-08, then migrated to the
centralized allowlist and re-proved on 2026-12-11, and proofs 8 and 9 on 2026-12-10, each with its
command and its output under it. Proofs 1–4, 6, 7 and 10 have not been run, so
apart from those three nothing above has been observed on this cluster: it is what the code is meant
to do, not a record of a ban. When the others are run, the operator writes one dated line per proof
under the list above with the command and the output it gave, and the shelf row's status becomes
`proved <date>`; in the same commit this opening sentence becomes the dated result, the banner's
**Verified** and this page's **Status:** line are replaced by that date, and the fifth paragraph of
[the security page](../security/README.md) is brought to the same state, so a `proved` shelf row never
sits above a body that still says the proofs were never run. One proof that fails is a fix to the
chart or the role, not a note here.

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

## Rotate a bouncer key

The LAPI registers a bouncer key once per name, and it never replaces one. Its start-up script — the
image's entrypoint, mounted into the LAPI pod as `/docker_start.sh` from
`crowdsec-docker-start-script-configmap` — calls `cscli bouncers add <name> -k <key>` only when the
name is absent from `cscli bouncers list`. Writing a new value into the Secret and restarting the LAPI
therefore changes nothing that works: the name is already there, the LAPI keeps accepting the old key,
and the enforcer that presents the new one is answered `403` and stops pulling decisions. Deleting the
registration is what lets the new key in, and deleting it is the half a rotation exists for — a retired
key that still authenticates is the failure this procedure prevents.

**Both windows are windows of no new enforcement, not of lifted bans.** For the `firewall` key the host
service keeps in the kernel the decisions it last pulled and adds no new ones until it authenticates
again. For `traefik` the window is wider: AppSec answers `401` to the plugin and the plugin is
fail-open, so requests reach authentik without the WAF until the router restarts. An address already in
the kernel set is still dropped throughout either.

**Status: proved 2026-12-10.** The `firewall` key was rotated end to end with these steps that day: the
LAPI logged `Registered bouncer for firewall` after its restart, `cscli bouncers list` showed the
bouncer polling again within ten seconds of the role run, `fw_bouncer_banned_ips` on `60601` carried
the community and the local bans, and `SecurityBouncerStalled` stayed `Normal` throughout. The
`traefik` steps have not been run; its row in `cscli bouncers list` shows no API pull, because the
plugin runs in AppSec mode and never asks for the decision list — which is why its own verification
reads the router's log instead.

Preconditions, and how to check them:

- the admin kubeconfig on the laptop: `cscli` runs inside the LAPI pod, and this repository's agent
  shells answer `403` to `kubectl exec`;
- `~/.config/secrets/homelab.env`, whose `CROWDSEC_BOUNCER_KEY` line is the same value as the
  `api-key` key of `security/crowdsec-bouncer-key`;
- both names are registered: `kubectl -n security exec deploy/crowdsec-lapi -- cscli bouncers list`
  names `firewall` and `traefik`. The `firewall` row polls every ten seconds, so its last poll is
  seconds old. Do not read a missing poll on the `traefik` row as a fault: the plugin runs in AppSec
  mode and does not pull the decision list, so its proof is below rather than there.

### The `firewall` key

The value is written in two places, and both need the new one before the LAPI restarts: `api-key` of
`security/crowdsec-bouncer-key`, which the LAPI reads as `BOUNCER_KEY_firewall`, and
`CROWDSEC_BOUNCER_KEY` of `~/.config/secrets/homelab.env`, which `ansible/roles/crowdsec` reads to
template the bouncer's file on `streaming`.

The steps write the new value first, which suits a routine rotation. If the key is being rotated because
it leaked, run step 2 before step 1: the old key's life ends at the delete, and the cost is a longer
stretch with no authenticated bouncer.

1. Mint the key, keep it in the password manager, and write it to both places:

   ```bash
   KEY=$(openssl rand -hex 32)
   kubectl -n security patch secret crowdsec-bouncer-key --type merge \
     -p "$(printf '{"data":{"api-key":"%s"}}' "$(printf %s "$KEY" | openssl base64 -A)")"
   ```

   Then set `CROWDSEC_BOUNCER_KEY=$KEY` in `~/.config/secrets/homelab.env` (mode 600). Before going on,
   check the Secret carries the new value without printing it — nothing below should put the key in
   shell scrollback:
   `kubectl -n security get secret crowdsec-bouncer-key -o jsonpath='{.data.api-key}' | base64 -d | wc -c`
   prints `64`.

2. Delete the old registration. The running bouncer starts answering `403` on its next poll, which is
   expected at this point:

   ```bash
   kubectl -n security exec deploy/crowdsec-lapi -- cscli bouncers delete firewall
   ```

3. Restart the LAPI. Its entrypoint finds no `firewall` and registers the value from the Secret:

   ```bash
   kubectl -n security rollout restart deploy/crowdsec-lapi
   kubectl -n security rollout status deploy/crowdsec-lapi --timeout=120s
   ```

4. Re-run the role, which writes the new key into
   `/etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml` and restarts the service through its
   handler. From `ansible/`:

   ```bash
   ansible-playbook playbooks/site.yml --limit streaming --check --diff
   ansible-playbook playbooks/site.yml --limit streaming
   ```

5. Verify, three ways. The LAPI knows the bouncer and it has polled since:

   ```bash
   kubectl -n security exec deploy/crowdsec-lapi -- cscli bouncers list
   ```

   The bouncer's own listener on `streaming` still counts the bans it holds:
   `curl -s http://127.0.0.1:60601/metrics | grep fw_bouncer_banned_ips`. And
   `journalctl -u crowdsec-firewall-bouncer -n 50` names no `403` since the restart;
   `SecurityBouncerStalled` stays `Normal`.

**To get back.** For a rotation done for convenience — a scheduled change, or a copy lost — the old
value is still in the password manager: write it into both places again, register it by hand
(`cscli bouncers add firewall -k <old key>`), and re-run the role. The bouncer polls the LAPI every ten
seconds, so it recovers on its own after that. **If the key was rotated because it leaked, there is no
way back**: destroy the stored value instead, and let the new key be the only one that works.

### The `traefik` key

Same delete-and-restart, with three differences: the key exists in two namespaces (`traefik` in
`security/crowdsec-bouncer-key` and in `kube-system/crowdsec-bouncer-key`), the Traefik pod reads its
copy from a mounted file at start, and AppSec is the component that rejects a wrong key (`401` on every
request, which the plugin answers by letting the request through).

1. Mint the key and write it to both Secrets:

   ```bash
   KEY=$(openssl rand -hex 32)
   kubectl -n security patch secret crowdsec-bouncer-key --type merge \
     -p "$(printf '{"data":{"traefik":"%s"}}' "$(printf %s "$KEY" | openssl base64 -A)")"
   kubectl -n kube-system patch secret crowdsec-bouncer-key --type merge \
     -p "$(printf '{"data":{"traefik":"%s"}}' "$(printf %s "$KEY" | openssl base64 -A)")"
   ```

2. Delete the registration and restart the LAPI:

   ```bash
   kubectl -n security exec deploy/crowdsec-lapi -- cscli bouncers delete traefik
   kubectl -n security rollout restart deploy/crowdsec-lapi
   kubectl -n security rollout status deploy/crowdsec-lapi --timeout=120s
   ```

3. Restart the router so it re-reads the mounted file:

   ```bash
   kubectl -n kube-system rollout restart deploy/traefik
   ```

4. Verify three things, none of which is the plugin's poll: `cscli bouncers list` names `traefik`,
   `https://authentik.kub.home.ashudev.com/` still answers its `302`, and the router's log names no
   `appsecQuery:unexpectedStatus` — the line the plugin writes when AppSec answers `401`.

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

## The WAF

The AppSec component looks at the request, not at the address's behaviour: the CRS rules know what a
path-traversal or an injection looks like, which `crowdsecurity/http-bf` cannot. It is on `nas` and
only the Traefik plugin calls it. The plugin is in the router's static configuration
(`cluster/helm/platform/traefik/values.yaml`) and the middleware that uses it is
`kube-system-crowdsec-appsec`, in `cluster/helm/platform/traefik-gate/templates/appsec.yaml`.

It registers itself with the LAPI at start-up, the way an agent does: its
`wait-for-lapi-and-register` init container calls the registration endpoint from its own pod address on
`nas`. That address is in `lapi.config.allowed_ranges` (`10.42.1.0/24`); without it the container
answers `401 IP not in allowed range`, the component never starts, and the route keeps going
uninspected because every failure knob is open. That is why the range names three pod CIDRs — the two
agent nodes and `nas` — and nothing else.

Three properties are deliberate:

- **One route.** Only `authentik.kub.home.ashudev.com` attaches it, for the first week. The sign-in
  page is public and is where every SSO flow starts, and it is also where a false positive is a
  lockout — which is why it is measured first. It inspects the whole host, not one path: the OIDC
  and flow endpoints are part of the same attack surface. FileBrowser is not in this slice, because
  its uploads are multi-gigabyte and the WAF would look at the first megabyte of each.
- **Mode `appsec`, not `live`.** The plugin's own IP check is off. The nftables bouncer already drops
  a banned address on every forwarded port, including the ones Traefik never sees; there is one
  enforcement point, and it is the firewall.
- **Two rule layers.** `crowdsecurity/appsec-virtual-patching` and
  `crowdsecurity/appsec-generic-rules` are in-band: a request matching a known-exploited CVE or a
  generic attack signature is refused with `403` before it reaches authentik. `crowdsecurity/crs`
  stays out-of-band: a CRS match raises an alert through `crowdsec-appsec-outofband` and never blocks
  by itself. The in-band collections were added after phase one's week with five CRS alerts and no
  false positive from the operator's own use (design §6.3, card #1229). The acquisition lists both
  configs, `crowdsecurity/appsec-default` first and `crowdsecurity/crs` second.

Every AppSec failure knob is `false`: if the component is down, unreachable, or cannot buffer a body,
the request proceeds. A WAF that takes the identity provider down with it is worse than no WAF. The
body cap is `1 MiB` rather than the plugin's 10 MB default, because the inspected bytes are buffered
inside the router: at the default, about twenty-six concurrent 10 MB posts would have exceeded the
router's 256Mi limit and taken every route down with it. A sign-in form is a few kilobytes, and the
rest of a larger body is still forwarded unchanged — only what the WAF reads is shortened.

The cost of that choice is that an AppSec outage is **silent** — the sign-in page keeps working, and a
dead WAF produces no `403` and no rule hit, which are the signals a WAF alert would read. The visible
signal is that the component's scrape stops: the `cs_features{feature="waf",type="appsec"}` series and
the `cs_appsec_*` families it publishes leave Prometheus, whose scrape of the pod's `/metrics` on
`6060` is the only thing watching it. (`cs_features{feature="waf"}` on its own does not disappear: the
LAPI and the agents publish it too, valued `0`.) `SecurityStackBlind` reads that scrape
since 2026-12-10 (card #1239) through `absent(cs_features{feature="waf",type="appsec"})`, so a missing
or unreachable `crowdsec-appsec` pod pages instead of waiting for someone to notice. The selector has
to name `type="appsec"`: the LAPI and the agents publish `cs_features{feature="waf"}` too, valued `0`,
so the bare family-wide `absent()` would stay green.

The `cs_appsec_*` families attribute traffic to the **caller**, not the visitor:
`cs_appsec_reqs_total` and `cs_appsec_rule_hits` carry `source` = the address of the component that
called the AppSec API — the Traefik pod — because upstream labels them with `RemoteAddrNormalized`.
A per-source WAF count therefore names the router, and the same number can split across Traefik pods
after a rollout. The address that matters is in the alert instead: the plugin sends the visitor's
address in `X-Crowdsec-Appsec-Ip`, and the scenario that raises the alert records it as the event's
source, which is the IP a decision would target. Read alerts (the LAPI's list or the web UI) to learn
who a CRS rule caught; read the `cs_appsec_*` families only for volume.

The web UI shows the same numbers on its Metrics tab, and it needs the endpoint named for that: its
AppSec, parser and scenario sections only display what the `/metrics` URLs it is given publish, and
the LAPI publishes none of those families. The chart lists the LAPI and `crowdsec-appsec-service:6060`
(`CONFIG_INSTANCES_0_METRICS_0` and `_1`). The agents' parser and bucket counters are deliberately not
listed: the one Service in front of the DaemonSet round-robins each scrape between two engines that
read different logs, so those counts would jump from pod to pod — Prometheus keeps them per pod.

The one path that is **not** fail-open is the plugin's own load. If the module cannot be read, or the
static configuration is malformed, the middleware cannot be built and the route that references it
answers `500` — that is a Traefik plugin failure, before any AppSec call exists, so no knob can catch
it. `abortOnPluginFailure` is `false` on purpose, so the rest of the router survives. The recovery is
to remove `kube-system-crowdsec-appsec@kubernetescrd` from the authentik route and re-sync: the page
comes back without the WAF, which is the right trade while the plugin is fixed.

The module is **vendored in the router's chart** since 2026-12-10
(`cluster/helm/platform/traefik/files/plugins/crowdsec-bouncer-traefik-plugin`, mounted as a local
plugin at `/plugins-local/src/github.com/maxlerebourg/crowdsec-bouncer-traefik-plugin`), so the
router reads it from a ConfigMap and touches no network at start-up. Before that it was
`experimental.plugins` with `version: v1.8.2`, and Traefik downloaded the archive from
`plugins.traefik.io` into an `emptyDir` on every pod start: an unreachable registry, or an upstream
tag that moved, left the authentik route at `500` until somebody fetched it. What fails now is only a
bad push — a module edited wrongly, or an `items` list in `values.yaml` that no longer matches the
vendored files — and the same recovery above applies. The provenance of the vendored version, and the
procedure to move it, are in
[`docs/runbooks/traefik-release.md`](traefik-release.md#the-crowdsec-plugin).

The failure is watched since 2026-12-10, from the router's own log line. `TraefikPluginDisabled` counts
`Plugins are disabled because an error has occurred.` in `kube-system/traefik` in the last hour and
carries `board: card`, because the router keeps serving and nothing else looks wrong; the Traefik
dashboard's *CrowdSec plugin failures, 24 h* tile reads the same line over a day. Both are on the
router's start-up only: a plugin that loads and then fails a request is the AppSec call above, which
stays silent by design.

The plugin reads its bouncer key from `/etc/crowdsec/traefik-bouncer-key`, mounted from the
`kube-system/crowdsec-bouncer-key` Secret; the LAPI holds the same value under the bouncer name
`traefik`. Both are made by hand, and the key is in `docs/secrets.md`.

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

### Stop the WAF blocking without stopping the firewall

An in-band `403` is AppSec refusing the request itself, not a decision, so the commands above do not
stop it: with the bouncer stopped, a request matching a virtual-patching or generic rule is still
refused. That matters on the sign-in page, where a false positive is a lockout. Two git changes undo
it, in order of how much protection they give up:

- Drop `crowdsecurity/appsec-virtual-patching` and `crowdsecurity/appsec-generic-rules` from
  `appsec.env.COLLECTIONS` in `cluster/helm/security/crowdsec/values.yaml`, leave
  `crowdsecurity/appsec-crs`, and push it; ArgoCD re-syncs and the AppSec pod comes back alert-only,
  as it was in phase one. The sign-in page stops refusing.
- Take the WAF off the route entirely, without touching the component: remove
  `kube-system-crowdsec-appsec@kubernetescrd` from the authentik route in
  `cluster/helm/authentik/` and re-sync. That is also the recovery for a plugin that fails to load
  (above), and it keeps the AppSec pod running so its metrics stay visible while the block is off.

Both are commits, never a `kubectl edit`: the Application's self-heal puts a hand edit back.

## An agent that will not start

An agent pod stuck at `Init:0/1` is not a LAPI problem. Read the init container:

```bash
kubectl -n security get pods -l type=agent
kubectl -n security logs <agent-pod> -c wait-for-lapi-and-register --tail=20
```

If the log ends in

```
api client register: api register (...) http 403 Forbidden:
API error: user 'crowdsec-agent-abcde': user already exist
```

then the pod restarted after its credentials were lost. The chart's init container runs
`cscli lapi register --machine "$USERNAME"` on every start, with `$USERNAME` set to the pod name, and
the credentials it writes live on an `emptyDir` inside the pod — a container restart keeps them only
while the pod object survives. The LAPI still holds a machine with that name, so the registration is
refused, and the init container retries forever. It is upstream
[crowdsecurity/helm-charts#252](https://github.com/crowdsecurity/helm-charts/issues/252), open, and
the chart exposes no way to make the init container conditional.

**Why the chart's own escape is not used here.** Upstream does select an idempotent `wait-for-lapi`
init container instead of the registering one, but only when `tls.enabled` and
`tls.agent.tlsClientAuth` are both true. That path needs a certificate for the LAPI and a client
certificate for the agents; there is no cert-manager in this cluster, and the chart mounts one Secret
into the whole DaemonSet, so every agent would present the same client certificate — one machine
identity in the LAPI instead of one per node. The fix is
[pull request #266](https://github.com/crowdsecurity/helm-charts/pull/266), still open, and
`cluster/helm/security/crowdsec/Chart.yaml` pins 0.24.3, the latest release. When a release carries
it, bump the pin (pattern D) and delete this section after one node has rebooted without the
failure — a pod delete cannot test it, because a pod delete renames the pod, which is exactly what
hides the bug.

**Recovery: delete the pod.** A new pod gets a new name, registers under it, and starts:

```bash
kubectl -n security delete pod <agent-pod>
```

Confirm both ends rather than the pod's phase alone: the replacement's init log prints
`Successfully registered to Local API (LAPI)`, and `up{job="kubernetes-pods", pod=~"crowdsec-agent.*"}`
reads `1` for every agent pod. `ScrapeTargetDown` clears once its `for` has elapsed again.

That leaves the old machine in the LAPI's list, heartbeating nothing. It is harmless — the whole
instance is gone — but it can be removed once the new pod is `1/1 Running`:

```bash
kubectl -n security exec deploy/crowdsec-lapi -- cscli machines list
kubectl -n security exec deploy/crowdsec-lapi -- cscli machines delete crowdsec-agent-abcde
```

The same trap hits `crowdsec-appsec` and `crowdsec-lapi`: any pod whose name is its machine name and
that restarts in place hits it. The symptom on those two is the same `403 ... user already exist` in
the `wait-for-lapi-and-register` log, and the recovery is the same deletion.

**The deletion is automated since 2026-12-08.** `templates/agent-guard.yaml` in the same wrapper
chart runs a CronJob every five minutes that deletes any pod in `security` whose
`wait-for-lapi-and-register` init container has restarted three or more times and is still not
Ready — exactly the trap above, whether it is the agent or AppSec. A new pod gets a new name,
registers under it, and starts, so a node reboot now heals itself instead of waiting for a person.
The guard is a workaround for the upstream bug, not a fix: when the chart pin moves to a release
that carries #266, delete `templates/agent-guard.yaml`, the `guard:` block in `values.yaml`, this
paragraph, and the "Why the chart's own escape" section above. The manual delete below remains for
the case where the guard is disabled.

While an agent is down, `cs_active_decisions{origin="crowdsec"}` is zero or absent and every ban the
dashboard shows comes from the CAPI blocklist; the router's access log is not being parsed at all.
`SecurityStackBlind` reads the `crowdsec-agent` DaemonSet's ready count and fires on this, so the
outage is not silent from 2026-12-04 onward.

## When a rule says the stack is blind

`SecurityStackBlind` fires when no new line reaches the log, when the agent has not parsed one, when
an agent pod of the DaemonSet is not ready, when the AppSec component's scrape is gone, when the LAPI
is unreachable, or when the bouncer's listener is down. In order:

1. `kubectl -n security get pods` — an `Init:0/1` agent is normally `wait-for-lapi`, so check the LAPI
   first; if its init log says `403 ... user already exist`, nothing is wrong with the LAPI and it is
   the registration trap: [delete the pod](#an-agent-that-will-not-start). The `agent-guard` CronJob
   deletes such a pod within about five minutes on its own; if it is still there after ten, suspect
   the guard (see its Job logs) before deleting by hand. Two agent pods are expected, one per node;
   one missing is the node's file, not the detector. A `crowdsec-appsec` pod that is Running and
   Ready can still be the fault: check `up{namespace="security",pod=~"crowdsec-appsec.*"}` — `0`
   means its `/metrics` on `6060` is not being scraped, or something between Prometheus and the pod
   is blocking the scrape. The WAF is fail-open, so the sign-in page keeps answering either way.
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
a stale key answers `403`, and an unreachable LAPI names the address. A `403` after a key rotation is
the expected half of a procedure that was not finished: the LAPI registers a name once, so the
registration has to be deleted before the new key can be — [Rotate a bouncer key](#rotate-a-bouncer-key).
Re-run the role once the key is in that file and the handler restarts the service.
