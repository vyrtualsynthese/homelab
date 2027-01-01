---
name: minecraft
description: "Use when work touches the homelab Minecraft server: adding or removing a whitelisted player or assigning their role, editing a spawn hub, sign, guide page, portal or border, running a console command over RCON, changing the minecraft-server chart, or answering how the worlds, access, moderation, exposure or backups work. Homelab-only; not for plugin, mod or datapack authoring."
---

# Homelab Minecraft server

One Paper server in namespace `minecraft` on `streaming`, managed by
`cluster/helm/minecraft/minecraft-server/` through the Application
`cluster/argocd/projects/minecraft/minecraft-server.yaml` (GitOps branch `develop`).
Changes go through git; never `kubectl edit` or apply a manifest by hand.

## Read the right page before acting

| Question | Page |
|---|---|
| add/remove a player, assign or change a role, verify | `docs/runbooks/minecraft-access.md` |
| moderator / admin staff rules and commands | `docs/runbooks/minecraft-moderation.md` |
| front door, beta verification, RCON refusal | `docs/runbooks/minecraft-exposure.md` |
| worlds, portals, spawn hubs, resurrection rules, beta status | `docs/how-it-works/minecraft.md` |
| plugin pins, commands, config details, beta operator checklist, known debt | `cluster/helm/minecraft/minecraft-server/README.md` |
| backup of the world claim (`minecraft-server-data`, stream `nodes.streaming`) | `docs/how-it-works/backups.md`, `docs/runbooks/restore.md` |

The chart README is the operating record for this server; the pages above win when they disagree.

## Server state and shell access are live facts, not assumptions

Check both before saying anything about them — the README's "State" paragraph lags
`values.yaml`, and a session's kubeconfig differs per session.

```bash
grep -n '^replicaCount:' cluster/helm/minecraft/minecraft-server/values.yaml
kubectl -n minecraft get deploy minecraft-server   # 1/1 Running on streaming since 4069a9941
kubectl auth can-i create pods/portforward -n minecraft
```

- `replicaCount` is `1` at the time of writing (the operator booted the beta for the
  exposure verification, commit `4069a9941`); it goes back to `0` if the operator says so.
  Never change it yourself — the beta gate and the front door are the operator's call.
  ArgoCD reports the Application **Progressing** rather than Healthy when nothing runs.
- An admin session carries `KUBECONFIG=~/.kube/config` (`system:admin`) and can
  `port-forward`; a read-only one carries `~/.kube/mcp-readonly.yaml` and gets `403` on
  `port-forward`. `kubectl auth can-i create pods/portforward -n minecraft` tells you which
  you have. If the answer is `no`, hand the RCON commands below to the operator to run from
  an admin session.

## Console access (RCON, the server's remote console)

RCON is a cluster-only ClusterIP Service `<fullname>-rcon` on `25575`, never a NodePort,
never forwarded by the router. From a session with admin kubeconfig:

```bash
kubectl -n minecraft port-forward svc/minecraft-server-rcon 25575:25575
```

In a second terminal at the repository root:

```bash
set -a; . ~/.config/secrets/homelab.env; set +a   # MINECRAFT_RCON_PASSWORD
python3 hack/minecraft_ops.py rcon "whitelist list"
python3 hack/minecraft_ops.py bootstrap --dry-run
python3 hack/minecraft_ops.py bootstrap
python3 hack/minecraft_ops.py spawn --dry-run
python3 hack/minecraft_ops.py spawn
```

- The password comes from `~/.config/secrets/homelab.env`, never as an argument, never
  printed, never committed. A missing Secret `minecraft-rcon` stops the pod at
  `CreateContainerConfigError`.
- The helper opens a fresh connection per command (Paper closes some, notably `/mv create`),
  retries a failed command once, and prints the reply. Do not hand-roll a socket client.
- A connection or authentication error means the pod is off or the port-forward is not
  running; stop there.
- `bootstrap` applies `bootstrap/worlds.txt`, `towny-worlds.txt`, `luckperms.txt` in that
  order. On a server that never ran it, run it **before the first whitelist add**: until
  `community` exists a first join lands in the non-playable primary `world`.
- `spawn` applies `bootstrap/spawn.txt`, `world-spawns.txt`, `docs-signs.txt`: it
  force-loads the hub chunks, places blocks/portals/signs/lecterns, `save-all flush`, then
  releases every force-load (also on failure). `bootstrap/farm-spawn.txt` is **player-run**
  by an in-game admin at the farm spawn (Towny NPC-mayor needs a player sender).

## Players

Whitelist and role are runtime state on the claim; change them only through RCON, never by
editing `/data/whitelist.json` or the LuckPerms database on the node.

```bash
python3 hack/minecraft_ops.py rcon "whitelist add <account>"
python3 hack/minecraft_ops.py rcon "lp user <account> parent set <viewer|vip|friend|moderator|admin>"
```

Use `parent set`, not `parent add` — exactly one role group per account, never `default`.
Never grant `multiverse.access.world` or `multiverse.access.*`. Verify with
`whitelist list` and the LuckPerms read-back in the access runbook (LuckPerms returns no
chat reply over RCON on Paper 26.3). Only the operator approves access and the role.

## Worlds

Four bases — `friends` (Amis), `community` (Communauté), `vip`, and the seasonal farm
`farm_s1` (bumped to `farm_s2`, … in `automation/map.yml`) — each with its own Nether and
End. The primary save `world` is **not playable**: no lobby rules, every role denied, and
the operator must never grant access or teleport players there; admin work inside it is
console-only. Lobby worlds generate no structures and no ores; the farm keeps vanilla
worldgen.

## Editing the map, guides and signs

Config and command lists are **generated**. Never hand-edit `bootstrap/*.txt`,
`config/plugins/*` or `config/datapacks/guide`.

1. Edit the source: `automation/map.yml` (worlds, season, borders, `spawn`,
   `world_spawns`) or `automation/guide.yml` (French guide pages, `signs:`, lecterns).
   Signs are French lines with `§` colour codes; coordinates and `rotation` are explicit.
   A sign has at most **four** `lines:` — a 26.x `front_text.messages` holds four entries,
   and `render` rejects or truncates more. Put a sign on the spawn plaza at `y: 72`.
2. Run `python3 hack/minecraft_automation.py render`. `check` (and the test suite) fails
   when a generated file differs from its source — commit source and generated files
   together.
3. Merge to `develop`; ArgoCD copies the config tree into `/data` on the next pod start
   (`config-copy`).
4. For hubs and signs, an admin runs `python3 hack/minecraft_ops.py spawn` over RCON
   after the sync (the generated lists are never applied at boot).

A one-off `setblock` over RCON only sticks in a loaded chunk: force-load it first
(`forceload add <x> <z>` in that world), place, then `forceload remove`. Prefer the
generated path above so the next reset rebuilds the same sign.

Do not write inside the world files on the claim; act through the server. The WorldGuard
`spawn` region protects each hub from players, not from the console.

## Upstream facts

Plugin and server versions are pinned in the chart (image tag and plugin URL + SHA-256 in
the README's tables; `docs/charts/README.md` carries the chart contract). For any Paper,
Multiverse, Towny, LuckPerms or WorldEdit command or default that the chart README does not
spell out, check the upstream documentation for the pinned version instead of answering
from memory.
