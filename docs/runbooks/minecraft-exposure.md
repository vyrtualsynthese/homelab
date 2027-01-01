# Expose the Minecraft beta behind the direct front door and prove it

> **In one line.** The Minecraft beta uses the router's direct `25565/TCP` forward to
> `192.168.1.46`, with Mojang online mode, an enforced whitelist, query off and Paper's
> packet limiter as the gate; this procedure records the controls and proves from outside the
> LAN that a status ping answers, an unlisted account is refused, a whitelisted friend or VIP
> joins and a bounded ping flood does not pin the server's CPU, while RCON stays cluster-only
> behind `kubectl port-forward`.
>
> **Use it when** the beta is about to be exposed or re-verified, a whitelist or router change
> is suspected, or you need the recorded front-door controls and the outside checks ·
> **Verified** 2026-12-17 for the cluster-only RCON docs against the chart, router table and
> regression tests (2026-12-16 for the rest); the
> outside client checks are **pending** the beta boot (`replicaCount: 0`) · **Kind:** how-to
>
> **Sources** `cluster/helm/minecraft/minecraft-server/values.yaml`,
> `cluster/helm/minecraft/minecraft-server/README.md`,
> `cluster/helm/minecraft/minecraft-server/templates/ingress.yaml`,
> `cluster/helm/minecraft/minecraft-server/templates/service-rcon.yaml`,
> `cluster/helm/platform/network-policy/values/minecraft.yaml`,
> `cluster/helm/platform/network-policy/values/kube-system.yaml`,
> `hack/check_exposure.py`, `hack/tests/test_minecraft_chart.py`,
> `docs/how-it-works/minecraft.md`, `docs/how-it-works/network.md`,
> `docs/runbooks/crowdsec.md`, `docs/agent-access.md`

## The front door and its controls

The operator chose a **direct** beta front door (card #423, 2026-12-16): no Velocity proxy, no
tunnel and no extra container. One Paper server listens on `25565/TCP`; the house router forwards
that port to `192.168.1.46` (`streaming`), Traefik accepts it on its `mc` entry point, and the
chart's `IngressRouteTCP` (`HostSNI(*)`) hands it to the `minecraft-server` ClusterIP Service.
TCP routes cannot carry an HTTP middleware, so the application is the gate. Online mode is Mojang's
account check; the whitelist is Paper's approved-account list.

| Layer | Control | Where it is recorded or checked |
|---|---|---|
| Router | One `minecraft` rule: `25565/TCP` → `192.168.1.46`, enabled; no DMZ host; no rule for RCON `30575` or `25575` | Livebox `Firewall/getPortForwarding` and `Firewall/getDMZ`, measured 2026-12-16; call recipe in [agent access](../agent-access.md#the-router-and-the-login-it-takes) |
| Traefik | `mc` entry point, `IngressRouteTCP` with `HostSNI(*)`, no HTTP route, no middleware | `cluster/helm/platform/traefik/values.yaml`, `cluster/helm/minecraft/minecraft-server/templates/ingress.yaml`, `hack/check_exposure.py` |
| Cluster firewall | `allow-minecraft-server` admits only Traefik on `25565`, Prometheus on `8080` and the backup stream on `25575`; default-deny policy in the namespace | `cluster/helm/platform/network-policy/values/minecraft.yaml` |
| Host firewall | CrowdSec's nftables bouncer on `streaming` drops a banned address on every forwarded port, including `25565`; it does **not** inspect Minecraft traffic, so its protection is the shared blocklist and protocol-native controls | [CrowdSec runbook](crowdsec.md#what-the-agent-does-not-see-the-non-http-ports) |
| Server gate | `ONLINE_MODE: "TRUE"`, `ENABLE_WHITELIST: "TRUE"`, `ENFORCE_WHITELIST: "TRUE"`; query off with `ENABLE_QUERY: "FALSE"` → `enable-query=false` | `cluster/helm/minecraft/minecraft-server/values.yaml`, `test_minecraft_chart.py` |
| Rate limits | Paper `packet-limiter` (per-connection packet-rate limit) and other Paper protections in the managed `config/paper-global.yml` | Card #418 owns that config; confirm it on the running beta below |
| RCON | `minecraft-server-rcon` ClusterIP `25575`, cluster-only; no NodePort (`30575` removed by card #1701), never in a Traefik route and never forwarded by the router; admins reach it through `kubectl -n minecraft port-forward svc/minecraft-server-rcon 25575:25575` | `templates/service-rcon.yaml`, `values/minecraft.yaml`, router table, `test_minecraft_chart.py`, `test_network_policy_chart.py` |

There is no layer-3 flood scrubbing (the provider is the answer to a volume flood, per
[the security detection design](../superpowers/specs/2026-11-25-security-detection-design.md));
the ping flood check below proves Paper's per-connection limit keeps a bounded burst from pinning
the server's CPU.

## Measured before the live checks (2026-12-16)

- Livebox `Firewall/getPortForwarding` listed seven enabled rules; the Minecraft rule is
  `minecraft`, protocol `6` (TCP), `25565` → `25565`, destination `192.168.1.46`. No rule names
  `30575` or `25575`; `Firewall/getDMZ` returned `{}`.
- Cluster read on 2026-12-16: `deployment.apps/minecraft-server` at `0/0`,
  `service/minecraft-server` ClusterIP `25565/TCP`, `service/minecraft-server-rcon` then still
  NodePort `25575:30575/TCP` (changed to ClusterIP `25575` by card #1701, see
  `cluster/helm/minecraft/minecraft-server/README.md`),
  `ingressroutetcp/minecraft-server-public` in namespace `minecraft`, and the four
  `network-policy-minecraft` policies present.
- `hack/check-exposure.sh --only minecraft` passes with the TCP route on `mc`; the chart's
  regression tests pass with `ENABLE_QUERY: "FALSE"`, no Velocity plugin in the `plugins` manifest,
  and no RCON port in any Traefik route.
- Live outside checks — status ping, unlisted join refusal, whitelisted join, ping flood and
  external RCON refusal — have **not** run: the server is at `replicaCount: 0` until the beta
  gate is accepted.

## Preconditions

- You run this from an admin session on the beta (`replicaCount: 1` on a temporary beta branch,
  after anti-cheat #418, anti-grief #419, snapshot consistency #1700 and access #421 are
  accepted). While `replicaCount: 0`, the router still forwards `25565/TCP`, but Traefik has
  no endpoint behind it and every ping is refused.
- Export `MINECRAFT_RCON_PASSWORD` from the secret store for the RCON commands; a missing Secret
  `minecraft-rcon` key `password` stops the pod before it starts.
- Have two test Java accounts ready: one **unlisted** (not in `/data/whitelist.json`) and one
  **approved** friend or VIP that you will add in step 3. An operator's own `admin` account is
  added separately by card #1702; never leave a player in `default`, and never give a player
  `admin`.
- You can connect from outside the house network (a phone on mobile data or a friend's
  connection), because the point of the check is the internet path, not the LAN path.

## Step 1 — Check the router and the chart before booting

1. Run the `Firewall/getPortForwarding` call from
   [agent access](../agent-access.md#the-router-and-the-login-it-takes) and read the table back:
   it must contain one enabled `minecraft` rule with protocol `6` (TCP), external and internal
   port `25565`, destination `192.168.1.46`, and no rule for `30575` or `25575`. Run
   `Firewall/getDMZ` and expect `{}`. If a rule names RCON, delete only that RCON rule before
   continuing.
2. Run the repository checks for the chart's exposure contract:

   ```bash
   ./hack/check-exposure.sh --only minecraft
   uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_minecraft_chart.py
   ```

   The render must still show exactly one Traefik route, the `IngressRouteTCP` on `mc`, and the
   Deployment environment must read:

   ```bash
   helm template minecraft-server cluster/helm/minecraft/minecraft-server --namespace minecraft \
     | grep -E 'name: (ONLINE_MODE|ENABLE_WHITELIST|ENFORCE_WHITELIST|ENABLE_QUERY)'
   ```

   `ONLINE_MODE`, `ENABLE_WHITELIST` and `ENFORCE_WHITELIST` are `TRUE`; `ENABLE_QUERY` is
   `FALSE`. Confirm no plugin URL in `cluster/helm/minecraft/minecraft-server/values.yaml`'s
   `plugins` list contains `velocity`.

## Step 2 — Confirm Paper's query and packet limits on the running server

With the beta pod running (`kubectl -n minecraft get deploy minecraft-server` shows `1/1`), read
the generated files from the server container in an admin session:

```bash
kubectl -n minecraft exec deploy/minecraft-server -c minecraft-server -- \
  grep -E '^enable-query=' /data/server.properties
kubectl -n minecraft exec deploy/minecraft-server -c minecraft-server -- \
  sed -n '/^packet-limiter:/,/^[^ ]/p' /data/config/paper-global.yml
```

`enable-query=false` is the query protocol off. The `packet-limiter` block must be present with an
`all-packets` entry and its interval, maximum packet rate and action (the stream-ping and
connection limits live there; card #418 owns the managed values). If `paper-global.yml` has no
`packet-limiter` block, stop: do not expose the beta until #418's config is in the rendered
ConfigMap.

## Step 3 — Whitelist only approved accounts and assign exactly one role

On the running server, add only the approved test account and give it its one role group (use
`friend` for a friend, `vip` for a subscriber/VIP):

```bash
python3 hack/minecraft_ops.py rcon "whitelist add <compte>"
python3 hack/minecraft_ops.py rcon "lp user <compte> parent set friend"
python3 hack/minecraft_ops.py rcon "whitelist list"
python3 hack/minecraft_ops.py rcon "lp user <compte> info"
```

`whitelist list` names only approved accounts; `lp user <compte> info` names exactly one parent
group, never `default` and never `admin` for a player. Removing a whitelist entry later cuts that
account off at its next join; record the account added and removed on card #423.

## Step 4 — Verify the chosen path from outside the LAN

Run these from a machine or phone on mobile data, not from the house LAN.

1. **Status ping (server-list response).** This asks the server for its version and player count
   over the same protocol a client list uses:

   ```bash
   uv run --with mcstatus python - <<'PY'
   from mcstatus import JavaServer
   status = JavaServer("minecraft.ashuvidz.com", 25565, timeout=5).status()
   print(status.version.name, status.players.online, status.players.max)
   PY
   ```

   Expect a reply whose version name contains `26.3` (record the exact string, the player count
   and the maximum). A refused connection means Traefik or the chart has no endpoint: check
   `kubectl -n minecraft get deploy,svc` and the `mc` entry point before going further.

2. **Unlisted account refused.** Join from the vanilla client with the unlisted test account.
   It must be refused before the world loads; record the exact refusal message client-side. A
   join that reaches `community` is a failed check: stop and verify `ENABLE_WHITELIST` and
   `ENFORCE_WHITELIST` in the pod, then `/data/whitelist.json`.

3. **Whitelisted friend/VIP joins.** Join from the same outside connection with the approved
   test account. It must reach the server and land in `community` (never the primary `world`);
   record the world name and that `lp user <compte> info` names the single role group. Remove
   the test account with `whitelist remove <compte>` after recording the result.

4. **RCON is cluster-only.** From the outside connection:

   ```bash
   nc -vz -w 5 minecraft.ashuvidz.com 30575
   nc -vz -w 5 minecraft.ashuvidz.com 25575
   ```

   Both must fail or time out; any answer means the router or a Traefik route exposes RCON.
   From the LAN, `nc -vz -w 5 192.168.1.46 30575` must also fail: the Service is a ClusterIP on
   `25575` with no NodePort (card #1701). The approved admin path is an admin kubeconfig and
   `kubectl -n minecraft port-forward svc/minecraft-server-rcon 25575:25575`, then
   `python3 hack/minecraft_ops.py rcon "list"` against its default `127.0.0.1:25575`. Read-only
   agent shells get `403` on `port-forward`. Never put the RCON password in a command line or
   a document, never add a NodePort or router rule, and never add a Traefik route for
   `30575`/`25575`.

5. **Bounded ping flood.** Read the server CPU first, send 2,000 status pings over 24 parallel
   workers (a bounded burst from one outside host), then read CPU again:

   ```bash
   kubectl -n minecraft top pod -l app.kubernetes.io/name=minecraft-server --containers
   uv run --with mcstatus python - <<'PY'
   import time
   from concurrent.futures import ThreadPoolExecutor
   from mcstatus import JavaServer

   def ping(_):
       try:
           JavaServer("minecraft.ashuvidz.com", 25565, timeout=3).status()
           return True
       except Exception:
           return False

   start = time.time()
   with ThreadPoolExecutor(max_workers=24) as pool:
       replied = sum(pool.map(ping, range(2000)))
   print(f"{replied}/2000 replies in {time.time() - start:.1f}s")
   PY
   kubectl -n minecraft top pod -l app.kubernetes.io/name=minecraft-server --containers
   ```

   Record the reply count, wall time and CPU before, during and after. The pass is: the CPU
   rises for the burst and returns to its idle level, the tick loop stays alive, and Paper's
   limiter limits or refuses excess ping connections (record the limiter's kick or drop lines
   from the server logs and the exact numbers). A server whose CPU stays pinned after the burst
   fails the flood check: lower the burst or move the card back to shaping.

## Step 5 — Record the evidence and decide

Post the measured table, the exact commands and the results on card #423, then update the status
line of this page only after every check above has run. The beta is ready for the gate only when
the status ping answers `26.3`, the unlisted account is refused, the whitelisted friend/VIP joins
`community`, RCON is cluster-only (unreachable from outside and the LAN, with no NodePort), and
the flood check leaves CPU bounded with the packet limiter recorded.

## Rollback

No step in this procedure changes the router rule or the world data. If a check fails and the
beta must stop answering, set `replicaCount: 0` in `values.yaml` on the beta branch (or revert
that beta branch) so the pod stops and the existing router forward reaches nothing. If the
router rule itself has to be closed temporarily, delete only `webui_minecraft` through the
Livebox `Firewall/deletePortForwarding` call with `{"origin": "webui", "id": "webui_minecraft"}`
and record the date and reason on card #423; restoring the forward is
`setPortForwarding` with protocol `6`, ports `25565` → `192.168.1.46`, enabled. Remove every
test account you added from the whitelist with `whitelist remove <compte>`. RCON is cluster-only
with no NodePort; it is not part of this path and is never forwarded.
