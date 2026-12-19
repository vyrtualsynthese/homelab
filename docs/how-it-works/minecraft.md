# Minecraft server: worlds, claims and death rules

> **In one line.** One Paper Minecraft server holds three permanent lobby worlds and one seasonal
> farming world: towns protect what players build, the lobby cannot be farmed for resources, the
> farming world resets each season, and what players bring home crosses the mailbox one way only.
>
> **Use it when** you need the in-game rules, wonder where a resource or a death drop went, or are
> checking what the beta still leaves open · **Verified** 2026-12-17 · **Kind:** explanation
>
> **Sources** `cluster/helm/minecraft/minecraft-server/values.yaml`,
> `cluster/helm/minecraft/minecraft-server/README.md`,
> `cluster/helm/minecraft/minecraft-server/bootstrap/worlds.txt`,
> `cluster/helm/minecraft/minecraft-server/bootstrap/towny-worlds.txt`,
> `cluster/helm/minecraft/minecraft-server/bootstrap/luckperms.txt`,
> `cluster/helm/minecraft/minecraft-server/bootstrap/farm-spawn.txt`,
> `cluster/helm/minecraft/minecraft-server/bootstrap/spawn.txt`,
> `cluster/helm/minecraft/minecraft-server/bootstrap/world-spawns.txt`,
> `cluster/helm/minecraft/minecraft-server/bootstrap/docs-signs.txt`,
> `cluster/helm/minecraft/minecraft-server/config/plugins/Multiverse-Portals/portals.yml`,
> `cluster/helm/minecraft/minecraft-server/config/plugins/WorldGuard/worlds/community/regions.yml`,
> `cluster/helm/minecraft/minecraft-server/config/config/paper-global.yml`,
> `cluster/helm/minecraft/minecraft-server/config/config/paper-world-defaults.yml`,
> `cluster/helm/minecraft/minecraft-server/config/plugins/Towny/settings/config.yml`,
> `cluster/helm/minecraft/minecraft-server/config/plugins/Towny/settings/Channels.yml`,
> `cluster/helm/minecraft/minecraft-server/config/plugins/Towny/settings/ChatConfig.yml`,
> `cluster/helm/minecraft/minecraft-server/config/plugins/LibertyBans/config.yml`,
> `cluster/helm/minecraft/minecraft-server/config/commands.yml`,
> `cluster/helm/minecraft/minecraft-server/config/plugins/GravesX/config/grave.yml`,
> `cluster/helm/minecraft/minecraft-server/automation/map.yml`,
> `cluster/helm/minecraft/minecraft-server/automation/guide.yml`,
> `cluster/helm/platform/network-policy/values/minecraft.yaml`,
> `docs/runbooks/minecraft-exposure.md`

Players arrive on a single Paper server and pick a world through Multiverse, the plugin (a
server-side program added to the Java server) that gives each map its own name, access and respawn
point. The server is **not running yet**: the chart still renders `replicaCount: 0`, and the beta
verification matrix and card #423 gate have not passed. The operator chose the direct router
forward `25565/TCP` → `192.168.1.46` as the beta front door for whitelisted friends and VIPs (card
#423, 2026-12-16), with no Velocity proxy or tunnel; only `replicaCount: 0` keeps nothing
answering on the chart's `IngressRouteTCP`. This page describes the rules the chart now configures;
the beta pass is what proves them in game.

Players should start with the French onboarding page,
[Rejoindre le serveur Minecraft](minecraft-onboarding.md): it carries the version, address,
whitelist request path (Discord Ashulab), rules summary and client-mod rule.

The chart README, `cluster/helm/minecraft/minecraft-server/README.md`, carries the exact pins,
commands and known gaps. The rest of the estate is in [Applications](applications.md), and what
backups cover is in [Backups](backups.md).

## The worlds

There are four base worlds, and each base has its own Nether and End linked only to that base's
overworld — no portal crosses from one base to another.

| Base world | Display alias | Purpose | PvP | Structures | Ores |
|---|---|---|---|---|---|
| `friends` | Amis | permanent lobby, friends group only | off | none | none |
| `community` | Communauté | permanent lobby, eventually public | off | none | none |
| `vip` | VIP | permanent lobby for subscribers/VIPs | off | none | none |
| `farm_s1` | Ferme | seasonal farming world (`farm_s2` next season) | on in wilderness | vanilla | vanilla |

The nine lobby worlds (three bases times overworld, Nether and End) are created with Multiverse's
`--no-structures` flag, so villages, trial chambers, mineshafts, strongholds, fortresses, bastions and
end cities do not generate there. HiddenOre 1.6.3 replaces the nineteen vanilla ore blocks (coal,
copper, iron, gold, diamond, redstone, lapis, emerald and their deepslate forms, nether gold/quartz
and ancient debris) with stone, deepslate or netherrack in newly generated chunks of those nine
lobby worlds only; `farm_s1*` and later seasons keep default ores because the global policy is off
and only the lobby world keys are listed as exceptions. HiddenOre replaced Ore-Control, which fails
to start on Paper 26.3 (upstream issue #59 open). The eleven non-ore `minecraft:ore_*` blobs
(andesite, diorite, granite, tuff, dirt, gravel, clay, magma, soul sand, infested stone, blackstone)
still generate in lobby worlds; the beta probes fresh chunks in a lobby Overworld, Nether and End
for absent ores and structures, and in `farm_s1*` for present ores. A small data pack,
`lobby-strip` (a folder of world-generation rules the server loads), turns off `monster_room` dungeon
generation globally because Paper loads worldgen data packs from the primary save for every
Multiverse world; `config-copy` copies it to `/data/world/datapacks/lobby-strip` on every pod start
(idempotently). The accepted costs are listed under [Known limits](#known-limits).

**The primary world `world` is not playable.** Paper creates `/data/world` as its primary save and
the global datapack host, and Multiverse auto-imports that save as the world named `world`. It is
not a lobby: it has no Towny rules, claims, border, keep-inventory or grave protection, and it must
never be a spawn or destination. The managed Multiverse-Core config
(`config/plugins/Multiverse-Core/config.yml`) sets `world.enforce-access: true`,
`spawn.first-spawn-override: true` and `spawn.first-spawn-location: community`; LuckPerms explicitly
denies `multiverse.access.world` for `viewer`, `vip`, `friend`, `moderator`, `admin` and `default`;
every playable role instead holds the base node `multiverse.teleport.self.w` plus the finer nodes
`multiverse.teleport.self.w.community` and `multiverse.teleport.self.w.farm_s1` (the farm node
follows the season). Multiverse's finer-teleport mode requires both the base node and the target's
finer node, so `/mvtp farm_s1` and `/mvtp community` work while `/mvtp world` stays refused: no
finer node or wildcard for `world` is granted, and `multiverse.access.world` stays denied. Only
`community` and the current farm get finer nodes; `friends`/`vip` travel is not widened here.
`bootstrap/worlds.txt` adds
defense-in-depth settings on `world` (PvP and hunger off, respawn in `community`, keep-inventory
on). The operator must never grant access to `world` or teleport players there — admin work inside
it is console-only. Run `bootstrap/worlds.txt` before adding anyone to the
whitelist or letting any player join: `community` exists only after that script runs, and until then
a first join cannot be sent there and would land in `world`.

The Nether and End respawn for each base's overworld, so dying in `friends_nether` returns you to
`friends`, not to another map. `friends` is permission-gated to the `friend`, `moderator` and `admin`
groups even among whitelisted players; `viewer` and `vip` cannot enter it by command, portal or
respawn.

## Spawn hubs, portals and protection

`community` spawn is `0.5, 72, 0.5`, facing south, on an organic coastal headland at y=71 built
by `bootstrap/spawn.txt` from the `spawn` block of `automation/map.yml`. It is no longer a flat
square slab: a solid foundation reaches down to y=58, the flat stone-brick plaza (radius 7) and
paths sit inside a sculpted headland, grass banks and trees sit inside, and grass, gravel and sand
slopes descend toward the water on the sea side. The perimeter target follows the
`shore_edge_heights` angle table in `automation/map.yml`, approximating the nearby terrain and
sea level, and the generator enforces the one-block step limit across the sculpted columns so no
two adjacent columns differ by more than one block; every terrace and bank is climbable. The east path holds the
Nether portal frame linked to `community_nether`; the west side holds the horizontal End portal
linked to `community_the_end`, both through the existing Multiverse-NetherPortals links. A north
stone-brick court holds three 5x5 Multiverse-Portals frames with no wall behind them: **Amis** to
`friends`, **VIP** to `vip` and **Ferme** to the current farm (`farm_s1` today). Entering one
teleports to that world's spawn; each portal has its own `multiverse.portal.access.<portal>`
node, granted only to roles allowed in both the source and destination worlds, with everyone else
denied explicitly and no wildcard. The primary world `world` has no portal.

Every other playable overworld has its own organized spawn hub from `bootstrap/world-spawns.txt`,
configured under `world_spawns` in `automation/map.yml`: `friends` at `-144, 64, -96`, `vip` at
`6, 63, -22` and the current farm at `12, 120, 28` (`farm_s2` next season). Each hub has a
stone-brick plaza with lantern posts, four cardinal paths, and at its south edge a return
Multiverse-Portals frame to `community` with no back wall and a French sign. The grass-world hubs
have trees, boulders and flowers; the mesa farm hub uses red sand, terracotta and stone bricks. The
world spawn is set at the plaza centre facing south, so a player arriving through the outgoing
portal sees the return portal ahead and can travel back to `community`. The Nether and End worlds
stay tied to their own base through Multiverse-NetherPortals and respawn to that base overworld;
they have no separate overworld-style hub or return portal.

All four overworld hubs are protected by a WorldGuard cuboid region `spawn` generated into
`config/plugins/WorldGuard/worlds/<world>/regions.yml` for `community`, `friends`, `vip` and the
current farm base. Each region covers the hub from bedrock to build limit (`-64..320`) and denies
`build`, `block-break`, `block-place`, `chest-access`, `pvp`, `mob-spawning`, `tnt`,
`creeper-explosion`, `other-explosion`, `fire-spread`, `lava-fire`, `pistons`, `enderman-grief` and
`wither-damage`; `use` stays allowed so players can read the guide lecterns, and `invincible:
allow` keeps players safe from damage. Owners and members are empty, and only operators with the
WorldGuard bypass remain exempt. This is separate from SpawnProtection 1.5's fixed 180-second
PvP shield described below.

Twelve French signs explain `/trigger aide`, `/town new <nom>`, `/plot claim`, `/mvtp farm_s1`,
`/rules`, `/helpop`, whitelist access through the Discord Ashulab, the Nether and End portals, the
three world portals and the return portals; two lecterns in `community` hold a written book built
from the same guide pages as `/trigger aide`. Sign lines and lectern positions live in
`automation/guide.yml`; signs are written as 26.x NBT text components (`{text:'...'}`), not JSON
strings. `render` regenerates the lists and `python3 hack/minecraft_ops.py spawn` applies them over
RCON: it force-loads `community`, `friends`, `vip` and the current farm hub, runs `spawn.txt`,
`world-spawns.txt` and `docs-signs.txt`, saves with `save-all flush`, then removes every
force-load (including on a failure). A reset rebuilds the same hubs from the chart.

## Beta status, whitelist and reset

The beta is whitelist-only from the first start: `ENABLE_WHITELIST: "TRUE"` and
`ENFORCE_WHITELIST: "TRUE"` set the vanilla whitelist, and `ONLINE_MODE: "TRUE"` keeps Mojang
authentication on. An unlisted account cannot join; add people to the whitelist before the beta
opens. Public access is a later, explicit operator change, never a default.

Access is invite-only: friends are always allowlisted; viewers and VIPs are approved by hand or
during an announced event; the whitelist stays required for every ordinary account; and opening the
server to the public is a later, explicit operator change. Each whitelisted account gets exactly one
of five role groups (`viewer`, `vip`, `friend`, `moderator`, `admin`); the add/remove procedure, the
role matrix and the staff rules are in
[the Minecraft access runbook](../runbooks/minecraft-access.md), and the moderation staff role and
its commands are in [the moderation runbook](../runbooks/minecraft-moderation.md#roles-commands-and-why-this-plugin-set).

The beta map may be reset freely once the rules are exercised. A reset starts a fresh season world
(`farm_s2`, `farm_s3`, …) with a fresh Multiverse-Inventories group and fresh Towny claims, so every
player starts with an empty farm inventory and no old claims. A new world is a new map with the base
border again; it is not a shrink of an existing map's border.

## Beta exposure: the direct front door

The beta is exposed to the internet through the **direct** router forward: `25565/TCP` reaches
`192.168.1.46` (`streaming`), Traefik accepts it on its `mc` entry point, and the chart's
`IngressRouteTCP` (`HostSNI(*)`) hands it to the single Paper server. There is no Velocity proxy,
tunnel or extra container. Because a TCP route cannot carry an HTTP middleware, the application
is the gate: `ONLINE_MODE: "TRUE"` (the account check with Mojang's session servers),
`ENABLE_WHITELIST: "TRUE"` and `ENFORCE_WHITELIST: "TRUE"`, query off with
`ENABLE_QUERY: "FALSE"` (`enable-query=false`), and Paper's `packet-limiter` (a per-connection
packet-rate limit, configured by card #418) against a ping flood. Open public access is a later,
explicit operator change, never a default.

The rest of the boundary is recorded beside that door:

- The Livebox table holds one enabled `minecraft` rule (`25565/TCP` → `192.168.1.46`), no DMZ
  host and no rule for RCON's `30575` or `25575` (measured 2026-12-16).
- The `allow-minecraft-server` NetworkPolicy admits only Traefik on `25565`, Prometheus on `8080`
  (mc-monitor) and `9101` (TickScope, the `minecraft-tickscope` scrape job) and the backup stream
  on `25575`; RCON is a cluster-only ClusterIP Service on `25575` (no NodePort `30575`, card
  #1701), reached by an administrator through `kubectl port-forward` and never behind Traefik or
  forwarded by the router.
- CrowdSec's firewall bouncer on `streaming` drops a banned address on every forwarded port,
  including `25565`, but it does read only HTTP; it does not inspect Minecraft connections, so
  its contribution is the shared blocklist while online mode, the whitelist and the Paper
  protections guard the game itself ([CrowdSec runbook](../runbooks/crowdsec.md#what-the-agent-does-not-see-the-non-http-ports)).
- There is no layer-3 flood scrubbing; a volume flood is the provider's answer, and the bounded
  ping flood test proves Paper's limiter keeps a burst from pinning CPU.

The exact outside verification (status ping, unlisted refusal, whitelisted join, ping flood and
RCON refusal) and the commands are in
[the exposure runbook](../runbooks/minecraft-exposure.md). Its live checks are **pending** the
beta boot; the router table, cluster objects and chart checks were recorded on 2026-12-16.

## Anti-cheat, Paper protections and metadata

GrimAC 2.3.75-a5e8a5d is the simulation anticheat (the server predicts legal
movement and flags reach, freecam, combat and movement cheats). It runs with
the config it generates on first boot — console alerts and log entries are on,
no automatic kick or ban is configured — because the chart does not override
its defaults; console alerts appear in Loki and are checked by the operator
with `/grim history`. The jar is pinned to its official Modrinth release and
its source and SHA-256 sit in the chart README's plugin table with every other
pinned plugin.

Paper's own protections live in the managed `config/config/paper-global.yml`
and `config/config/paper-world-defaults.yml` (Paper 26.3 build 277 defaults
with the security fields changed):

- **Anti-xray, engine mode 2.** Paper's recommended configuration: fake ores
  hide real ores and cave faces below `max-block-height: 64` (`air`, every
  overworld and Nether ore and the raw-metal vein blocks are in `hidden-blocks`;
  stone, deepslate, tuff, amethyst and the block-entity chests, barrels and
  spawners go in `replacement-blocks` as Paper's mode-2 example prescribes).
  Keeping the height at 64 avoids filling surface air with fake ores; ores
  generated above y=64 (some coal/emerald) stay visible. The cost is cosmetic
  fake Nether ores in overworld stone and possible client FPS drops when `air`
  produces many holes; both are accepted to defeat X-ray.
- **Packet limiter.** The Paper defaults stay: 500 packets per 7 s across all
  serverbound packets (kick), and the recipe-book override. Server-list
  `minecraft:ping_request` and `minecraft:status_request` get a 5-per-7-s
  `DROP` override so one connection spamming ping is ignored; Paper's limiter
  is per connection, so a flood across fresh connections is a recorded limit.
- **Unsupported settings.** The reviewed defaults stay safe: headless pistons,
  permanent block-break exploits, piston duplication and unsafe end-portal
  teleportation are off, username validation and equipment updates remain on,
  and `dont-sanitize` is empty.

**What the server still shows.** `ENABLE_QUERY: "FALSE"` closes the GameSpy4
query listener, while `ENABLE_STATUS: "TRUE"` keeps the server-list MOTD
answerable for the beta probe; `HIDE_ONLINE_PLAYERS: "TRUE"` removes the player
sample names. LuckPerms denies `bukkit.command.plugins`, `bukkit.command.version`
and `bukkit.command.paper` to every player role, `moderator` and `default`
(the `admin` group keeps them for maintenance). The server-list ping still
reveals the MOTD, exact Paper version/protocol and online/max counts, and
command names remain in chat help/tab completion — stock Paper cannot hide
those without a proxy or plugin. `ENFORCE_SECURE_PROFILE: "TRUE"` requires
Mojang-signed chat profiles, matching online mode: legitimate Microsoft accounts
sign chat, the login popup warning about editable chat is gone, and a client
without a signed profile is refused. The server's own moderation record stays
LibertyBans, Prism, Loki and the Discord report channel; blocking the client
report UI absolutely still needs a proxy or plugin. The French MOTD is two lines
and shows `https://ashuvidz.com/minecraft/` as plain text because vanilla
server-list MOTD has no clickable link without a proxy or plugin. `OPS` names
only `vsynthese`; no player role holds op or a wildcard beyond the scoped
`libertybans.*`/`prism.*` trees on `admin`.

**RCON exposure (checked 2026-12-16, re-checked 2026-12-17).** RCON exists
only on the `minecraft-server-rcon` Service as `ClusterIP` port `25575` (no
NodePort; card #1701 removed `30575`), and the game Service is
`ClusterIP: 25565`. No Traefik route references it, Traefik's ports do not
include 30575/25575, and the Livebox `Firewall/getPortForwarding` table returned
seven forwards (80, 443, 21027, 22000, 25565, 51821, 51822) with no 30575 or
25575 forward and no DMZ host. The namespace NetworkPolicy admits 25575 only
from the backup snapshot pod and carries no LAN `ipBlock` peer; an administrator
reaches it through `kubectl port-forward svc/minecraft-server-rcon 25575:25575`
from an admin kubeconfig.


## Land: towns, claims and leaving

Towny, the claim plugin, treats a town as a set of claimed chunks and a **townblock** as one
16×16 chunk column. Every player gets their own solo town by default; joining another player's town
is voluntary. A town's size and outpost count follow the number of residents `R` and the tier index
`n`:

- Resident thresholds per tier: `R_n = n(n+1)/2` — settlement 1, hamlet 3, village 6, town 10,
  city 15, metropolis 21, megalopolis 28.
- Claim cap: `C(R) = 8 + 4R + floor(R²/16)` townblocks. The convention reserves `4R` townblocks for
  residents' homes; the common pool `8 + floor(R²/16)` is not enforced per plot by Towny.
- Outposts: `O_n = 1 + floor((n-1)/2)` — at least one, so every town can protect its own Nether
  portal. An outpost starts as one detached townblock and still counts against `C(R)`.
- Safeguards: a 5-chunk buffer from another town's plots (same-nation towns may meet), 5 chunks from
  a town's homeblock, and an outpost at most 32 chunks from the town's own plots.

There is no economy and no war: Towny runs with `using_economy: false`, so no taxes, bank, upkeep or
sale prices exist, and `war_allowed: false` plus `/townyworld toggle warallowed off` in every world
replaces war. SiegeWar and the event-war add-on are not installed. Overclaiming cannot steal land.
Plot moves use a zero-price sale and re-claim so protection never drops in the gap.

Inside a claim, the plot owner controls build, break, container and switch access; other residents
and outsiders are denied by default. Town-owned plots (roads, spawn and public land) are controlled
by the mayor, while resident plots stay private from the mayor. A mayor gets `towny.claimed.townowned.*`
for town-owned land and none of `towny.claimed.owntown.*`, resident-plot eviction, plot unclaim,
`plot asmayor` or town delete; forced cleanup is admin-only. If a mayor leaves, `/town set mayor`
transfers the town to a resident first. Voluntary leaving hands the plot and what is on it to the
town as an understood cost, and the join message warns of that.

**Abandoned plots revert slowly, not instantly.** Towny's native `revert_on_unclaim` restores an
unclaimed plot from its pre-claim snapshot at a slow speed, so there are no permanent automatic
ruins. The `block_ignore` and `block_whitelist` settings leave valuable blocks, containers, spawners
and rare items out of the ignore list so they disappear with the revert rather than dropping as
loot. Stock Towny has no lock that blocks a new claim until the revert finishes: a fast re-claim can
interrupt the revert, and the operator accepts that race as marginal. Rare blocks and valuable
builds belong inside claims, never in unprotected wilderness.

**Lobby wilderness is not buildable.** LuckPerms world contexts deny `towny.wild.*` in all nine
lobby worlds, so players build only inside Towny claims there. In the farm worlds `towny.wild.*` is
allowed, so the wilderness is open for mining, building and PvP.

## Death, graves and protection

| World | PvP | On death | Cost |
|---|---|---|---|
| Lobby (all nine worlds) | off in wilderness and claims | `keep_inventory` is `true` | respawn only |
| Farm (`farm_s1*`) | on in wilderness; a plot owner may toggle PvP on their own plot | everything drops into an owner-only grave; half the XP points go into the grave | the other half of the XP is lost, and the player must run back to the grave |

**Lobby death** costs only the respawn: items and XP stay with the player, and no grave is created.
Lobby PvP is off through Towny's world settings. Plot protections default to owner-only, with fire
and explosion off, mobs on and mob griefing off.

**Farm death** has no keep-on-respawn. The approved rule was owner-only grave access, no killer
access, safe placement above lava or the void, no `/grave tp`, and keep equipment with half the XP
lost. The maintained grave plugin GravesX has no per-slot switch to keep armour, weapons and tools on
respawn: it stores the whole inventory in the grave. The configured rule is therefore the closest
achievable one: the full inventory (including armour, weapons and tools) stays in a grave that never
expires and is locked to its owner forever; opening by right-click works for the owner only, never
for the killer or anyone else. Void and lava deaths relocate to a safe block, `/grave tp` and its
permission are disabled, and `experience.store: 0.5` puts `floor(total XP points × 0.5)` in the grave
while the other half is lost, not dropped. Respawn leaves the player with an empty inventory and
starts a corpse run back to the grave. A grave cannot be broken by players, moved by pistons, blown
up by explosions or auto-looted by sneaking; if destroyed it loses its contents rather than dropping
them into unclaimed wilderness. The grave cap is 18 (`max: 18`) with `replace-oldest: false`: a
19th death cannot create a grave, and `failure-keep-inventory: true` keeps the inventory instead of
dropping loot. This adjustment and its cost are recorded for the beta review.

**Spawn protection** is two layers. WorldGuard's `spawn` region in each of the four overworld
hubs denies building, breaking, chest access, PvP, damage, mob griefing and mob spawning
inside the hub while leaving `use` allowed for lecterns (see [Spawn hubs, portals and
protection](#spawn-hubs-portals-and-protection)). On top, SpawnProtection 1.5 gives a PvP-only
fixed 180 seconds after respawn (`protection.default-seconds: 180`, inside the 120–180 s
window), restarting on every death, ending when the protected player attacks, with the plugin's
mob shield off so PvE, TNT and lava still kill outside the hub. It has no escalation or kill-count
option; the daily claim is off because it would add 1800 seconds. The plugin has no world filter,
so its PvP-only protection applies in every world; lobby PvP is off through Towny, so it is
harmless there. The farm spawn is also an admin-owned Towny claim (`spawn_ferme`, an NPC mayor)
created once from `bootstrap/farm-spawn.txt`; it locks PvP, fire and explosion off, allows mobs,
and denies outsiders build, destroy, item use and switch.

## One-way resource flow

Multiverse-Inventories gives the lobby worlds one inventory group and the farm worlds another, each
with its own inventory, ender chest and stats. Nothing carried in the farm inventory or farm ender
chest reaches the lobby that way. To move resources out, MailboxGUI provides the mailbox:

- In the farm worlds a player may use `/mb send package` to send a package to themselves, and may
  **not** open a mailbox.
- In the lobby worlds a player may open `/mb open` and receive packages, and may **not** send one.

LuckPerms world contexts enforce both directions in all twelve beta worlds. Physical mailboxes are
lobby-only as well: MailboxGUI 6.1.0 has no world-aware registration permission, and its
`mailboxgui.player.use` node defaults to `true` for every player and is shared by both the allowed
farm `/mb send package` and `/mb register`, so it cannot be denied in the farm without breaking the
required send command. WorldGuard's global `blocked-cmds` flag on the three `farm_s1*` worlds
therefore blocks every `register`/`inscrire` alias, including admin forms, in English and French.
Public-access mailboxes, Post Office NPCs and the starter mailbox kit are disabled or denied. The
mailbox config contains no economy and forces no resource pack on clients. Each new season world
needs the same three `/rg flag` lines added to its bootstrap. The two live probes — lobby `/mb send
package` refused, and farm `/mb open` refused plus physical mailbox registration refused while
`/rg flags -w farm_s1 __global__` shows the active 38-entry `blocked-cmds` — are **load-bearing beta
gate items, not optional checks**: because the shared `mailboxgui.player.use` default fails open, a
failure in either probe keeps `replicaCount: 0` until the filter or permission split is fixed.

## Borders

Every world has a border that can only grow during a map's life. The base radius is `B0 = 2000`
blocks and the cap is `Bmax = 6000`. With `P*` the peak active players in a rolling 30-day window
and `A*` the peak claimed townblocks, both watermarks only ever rise:

```text
B_target = min(Bmax, ceil(B0 + 64*sqrt(P*) + 16*sqrt(A*)))
B_new    = max(B_current, B_target, B_manual)
```

The radius applies per dimension: the Nether gets `ceil(B/8)` and the End gets `B`. Towny does not
move borders; an operator applies the new diameter with Multiverse when a threshold is crossed, and
never lowers an existing border. The bootstrap sets the initial diameters at `2 * 2000 = 4000` for
overworld and End and `2 * ceil(2000/8) = 500` for the Nether. A new season world is a new map and
starts at the base again. Verified against the running server on 2026-12-19: all twelve playable
worlds (`friends`, `community`, `vip`, `farm_s1` and their `_nether`/`_the_end` pairs) report
`4000.0` wide for each overworld and End and `500.0` wide for each Nether from `/mv worldborder
get <world>`; the non-playable primary world `world` is not part of the map set.

## Chat, équipes et automatisation

Le chat courant de Strings 1.8.0 est **de proximité** : par défaut, un message part aux joueurs à
moins de 100 blocs dans le même monde. Chaque monde a aussi son canal `monde_<id>` (les messages
restent dans ce monde) et le canal `global` reste disponible ; `/c list` les affiche,
`/c <canal>` change de canal actif (l'alias `/c` de Strings est la commande documentée, car la
commande `/channel` de TownyChat porte le même nom). `/msg` et `/r` chuchotent, `/ignore` bloque
un joueur, `/broadcast` fait une annonce et `/team` ouvre le menu d'équipe. StringsModeration
applique un délai de 3 secondes, bloque les répétitions, les liens hors liste blanche et les mots
interdits sur ces canaux.

Donut Teams 2.0.2 fournit les équipes (invitations cliquables, chat d'équipe `/tc`, dégâts entre
équipiers désactivés par défaut). Ses niveaux, banque, coffre partagé, alliés/ennemis,
statistiques, chat d'alliés, maisons d'équipe et notifications sont désactivés ou retirés des
rôles ; les menus et messages joueurs sont en français. `/tc` et son alias `/tchat` restent le
chat d'équipe, et `/ac`/`/achat` le chat d'alliance désactivé.

TownyChat 0.122 fournit le chat de ville et de nation : `/vchat <message>` parle à sa ville et
`/nchat <message>` à sa nation, sans changer le canal actif du joueur ; un joueur sans ville ou
sans nation ne peut pas utiliser le canal correspondant. TownyChat ne formate que les canaux
TOWN et NATION (`modify_chat.enable: false`) et le chat normal reste donc dans Strings. Son canal
par défaut factice est refusé par LuckPerms pour tous les rôles et pour `default`, et les tags et
formats de canal sont en français ; ses messages passent par les traductions `fr-FR` de Towny.
Les commandes restent séparées : `/tc`, `/tchat` et `/ac` sont à Donut Teams, `/c` à Strings, et
TownyChat n'utilise que `/vchat` et `/nchat`.

La proximité vocale (Simple Voice Chat) n'est **pas installée** : elle exige un mod client chez
chaque joueur et un port UDP. Le chat texte couvre le besoin sans mod ; la voix demanderait une
dérogation écrite de l'opérateur et un changement dédié.

L'aide en jeu est un datapack `guide` : à la première connexion, il souhaite la bienvenue (en
nommant `/trigger aide` et `Premiers pas`) et ouvre le menu ; `/trigger aide` rouvre les pages
françaises cliquables, dont `premiers_pas` en première position après le menu, puis `connexion`,
`regles`, `mondes`, `claims`, `mort`, `ressources` et `commandes`. Les boutons du menu lancent
`/trigger aide set <n>` ; les lignes de commande de jeu sont cliquables pour remplir le chat
(`suggest_command`, par exemple `/mvtp farm_s1`, `/mvtp community`, `/town new`, `/plot claim`,
`/mb send package`, `/mb open`, `/helpop`) et le joueur appuie ensuite sur Entrée. La page
`connexion` contient aussi des liens cliquables vers `https://ashuvidz.com/minecraft/` et le
Discord Ashulab, et rappelle que la bêta peut être remise à zéro. Le spawn de `community` est bâti
par `bootstrap/spawn.txt` (presqu'île paysagée, place, portails Nether et End, tribunal des portails
Amis/VIP/Ferme) et les spawns de `friends`, `vip` et `farm_s1` par `bootstrap/world-spawns.txt`
(places, portails de retour Communauté) ; `automation/guide.yml` déclare les panneaux français et
deux pupitres dont les livres sont générés depuis les mêmes pages ; chaque spawn est protégé par
une région WorldGuard `spawn` ; `python3 hack/minecraft_ops.py spawn` applique les listes par
RCON. La carte et les fichiers
qui en dépendent sont générés depuis `automation/map.yml`
(`python3 hack/minecraft_automation.py render`) : changer `season` passe la ferme à `farm_s2` et
met à jour mondes, liens, permissions, inventaires, boîte aux lettres, tombes, canaux de monde et
la liste de commandes de spawn.

L'agent conduit le serveur par RCON sur le Service `minecraft-server-rcon` (ClusterIP, port
`25575`), accessible uniquement depuis le cluster : jamais en NodePort, jamais derrière Traefik ni
le routeur. Un administrateur ouvre `kubectl -n minecraft port-forward svc/minecraft-server-rcon
25575:25575` depuis une session admin, puis `python3 hack/minecraft_ops.py rcon "<commande>"`
(envoie une commande, `127.0.0.1:25575` par défaut) ; `bootstrap` applique les listes mondes,
Towny et LuckPerms, et `spawn` construit le spawn, les panneaux et les livres. Le mot de passe vit
dans le Secret `minecraft-rcon` et dans `MINECRAFT_RCON_PASSWORD`, jamais dans git. Une seule
liste reste jouée en jeu par un administrateur : `farm-spawn.txt` (la ville NPC de Towny exige un
joueur).

## Moderation, reports and appeals

Moderation is a staff role, not a player one: `moderator` is a non-operator LuckPerms group
distinct from `admin` and from `viewer`/`vip`/`friend`. It sees every lobby and the farm, never the
primary world, and carries LibertyBans 1.1.4 permissions for UUID-targeted bans, mutes, warnings,
kicks and their undo and history commands, plus Prism lookup and rollback; it has no IP targeting,
silent mode, reload or admin permissions. `admin` has the full `libertybans.*` and `prism.*` trees.
Regular roles are denied the command nodes, and nobody in a role group is op (`OPS` names only the
operator).

Reports arrive by in-game `/helpop` or the Discord `#signalements-minecraft` channel. A moderator
opens one Discord case thread, keeps screenshots, the server log from Loki and the Prism lookup
there, and applies the least punishment that stops the behaviour; block damage is previewed in
Prism before a rollback. A punished player appeals in `#appels-minecraft`, where a second staff
member decides and records the outcome in the same thread; `/history` holds the LibertyBans
record. Prism 4.5 logs block and container changes across all twelve playable worlds and keeps its
SQLite database at `/data/plugins/prism/prism.db`; retention is 30 days in both Loki and Prism
(the daily `before:30d` purge in `config/plugins/prism/prism.conf`). A rollback rehearsal on a
disposable Paper 26.2 copy (before the 26.3 upgrade) is recorded in the chart README and on card #419. The full procedure,
the Discord handoff text and the beta probes are in
[the moderation runbook](../runbooks/minecraft-moderation.md).

StringsModeration's cooldown, URL whitelist and banned-word filters cover only Strings channels;
TownyChat's `/vchat` and `/nchat` have only its 3-second spam delay and no filter hook. The beta
probe confirms whether a LibertyBans mute reaches both chat plugins and records any bypass.

## French content and client mods

Everything a player reads in game is in French: the server MOTD, world display aliases, Towny
`fr-FR`, MailboxGUI French, GravesX `fr-FR` messages, holograms, compass, obituary and GUI text, and
the configurable SpawnProtection messages. World IDs, config keys and repository docs keep their
internal English names so commands stay maintainable. Two plugin gaps are recorded rather than
hidden: SpawnProtection 1.5 hardcodes some English player strings in its listeners and command with
no locale file to translate them, and NoCure 1.2.1 hardcodes an English notification line that
goes only to the server console (`notifications.operators: false`), not to players. These are
checked during the Task 7 beta pass.

No client-side mod is required by default; the server is fully playable on a vanilla Minecraft
client. Optional client-side mods for ease of use or accessibility are accepted and encouraged. A
specific client-side mod or modpack becomes required only under an explicit operator waiver recorded
before adoption; server-side plugins and data packs remain the default, and no Velocity proxy is
used.

## Backups

The world and the plugins' databases live on the `local-path` claim `minecraft-server-data` (`20Gi`,
pinned to `streaming`), not on NFS. The claim is in the backup matrix as the
`minecraft-server-data` row under `nodes.streaming` in `cluster/helm/backup/values.yaml` (added
2026-12-17, card #422): it measured 460.1 MB on disk and stages all five live plugin SQLite
databases through SQLite's backup API — `plugins/DonutTeams/teams.db`,
`plugins/GrimAC/data/history.v1.db`, `plugins/MailboxGUI/data/data.db`,
`plugins/WorldGuard/cache/profiles.sqlite` and `plugins/prism/prism.db` — while the rest of the
claim is file-copied. The two H2 plugin databases (LuckPerms and GravesX) are not SQLite and travel
in the claim copy. The general backup shape is in [Backups](backups.md).

Snapshot consistency is wired into the backup chart's `nodes-streaming` job (card #1700): around
staging and restic it sends `save-off`, `save-all flush` and then always `save-on` over RCON in a
`finally` block, so the server pod never runs the backup and the world files are not copied while
half-written. The job reads the password from Secret `backup-minecraft-rcon` in the `backup`
namespace (same value as `minecraft/minecraft-rcon`) and reaches the RCON Service directly on port
`25575`, never through the router. If a job is killed mid-snapshot and saving is left off, recover
from an admin session with the RCON port-forward running and `python3 hack/minecraft_ops.py rcon
"save-on"`, then confirm the reply says saving is enabled. On the running beta server the RCON
guard held saves off around the first snapshot with this row and `save-on` replied
`Saving is already turned on` afterwards; the restore drill is recorded in the drill log of
[`restore.md`](../runbooks/restore.md).

## What the chart delivers, and what the operator runs once

The chart pins the plugin jars to exact releases for Paper 26.3 (no `latest` URLs) with their
SHA-256 in `cluster/helm/minecraft/minecraft-server/values.yaml`'s `plugins` list. A
`plugin-bootstrap` init container downloads each jar into `/data/plugins`, verifies it against that
hash and fails the pod before the server starts on a mismatch; the server container no longer
receives a `PLUGINS` URL list, so the server image cannot download around the check. The same
chart renders the managed files under `cluster/helm/minecraft/minecraft-server/config/` into a
ConfigMap:
Paper's global and world-defaults configs, Multiverse-Core (the primary-world access and
first-spawn config), Towny, Multiverse-Inventories, Multiverse-NetherPortals, MailboxGUI,
SpawnProtection, GravesX (including its French locale), NoCure, Donut Teams, Strings,
StringsModeration, TownyChat, LibertyBans (French messages and the managed `commands.yml` alias
routing), the managed HiddenOre ore-removal config, plus the `lobby-strip` and `guide` data
packs. GrimAC, LuckPerms and WorldEdit have no files under `config/`; GrimAC runs its generated
defaults, while Multiverse-Portals' `portals.yml` and WorldGuard's per-world `regions.yml` are
managed under `config/plugins/`. One `config-copy` init
container copies those files into `/data` on every pod start (idempotently), including both packs
under `/data/world/datapacks/`, chowns each copied path to `1000:1000` and never replaces world
data, plugin databases or unmanaged files. Checksum annotations on the pod roll it when a managed
file, a plugin URL or a plugin hash changes.

The `bootstrap/` files are generated from `automation/map.yml` and `automation/guide.yml`; worlds,
Towny and LuckPerms lists are applied from an admin session over the RCON port-forward with
`hack/minecraft_ops.py bootstrap`, never automatically by the chart:

1. `worlds.txt` runs once from the console after the server has generated its plugin configs and
   **before anyone is whitelisted or joins**: it re-asserts the Multiverse-Core settings, locks down
   the non-playable primary world `world`, creates the twelve playable worlds, French aliases,
   respawn worlds, Nether/End links, borders, `keep_inventory` per world, the farm-world WorldGuard
   command blocks and the initial Towny world setup order.
2. `towny-worlds.txt` runs once on the console after the worlds exist; it turns on Towny and claims
   per world, disables war, enables `revertunclaim` and sets PvP off in the lobbies and on in the
   farm.
3. `luckperms.txt` creates the five groups (`viewer`, `vip`, `friend`, `moderator`, `admin`) and applies the world-context permissions for lobby
   access, the explicit `multiverse.access.world` denial for every role and `default`,
   `towny.wild.*`, the one-way mailbox, the grave teleport denial and the moderation permissions
   for `moderator` and `admin`. Assign each whitelisted player exactly one role group, never the
   default group.
4. `farm-spawn.txt` runs as an in-game admin standing at `farm_s1` spawn (not from the console): it
   creates the NPC-owned `spawn_ferme` town, claims the spawn buffer and locks its flags.
5. `spawn.txt`, `world-spawns.txt` and `docs-signs.txt` are applied together by
   `python3 hack/minecraft_ops.py spawn`: the helper force-loads the community spawn and the
   Friends, VIP and farm spawn hubs, builds the coastal headland, community Nether/End portals,
   portal court, the three return-spawn hubs, sets each world spawn, places the French signs and
   fills the lectern books, saves, and releases every force-load. The WorldGuard spawn regions
   and Multiverse-Portals definitions arrive as managed `config/` files on pod start.

Before the first boot, create the Secret `minecraft-rcon` with key `password`; the chart maps it to
Paper's `RCON_PASSWORD` and never renders a literal. The RCON Service is cluster-only (ClusterIP,
port `25575`): never expose it as a NodePort, never forward it at the router and never add a Traefik
route for it. From an admin session, `kubectl -n minecraft port-forward svc/minecraft-server-rcon
25575:25575` is the approved path.

## Known limits

- The beta booted on Paper 26.3 on 2026-12-17; plugin behaviour on Paper 26.3 (the 21 baseline
  pins enabled on a disposable 26.3 start, plus TickScope 2.1.1 on a separate 26.3 start;
  HiddenOre's per-world ore removal is checked on a local chunk generation), the `/datapack list`
  check for `lobby-strip`, the heap and JVM flags, and every rule above are beta verification
  items, not measured facts.
- Replacing Ore-Control with HiddenOre restored the eleven non-ore `minecraft:ore_*` features
  (andesite, diorite, granite, tuff, dirt, gravel, clay, magma, soul sand, infested stone,
  blackstone) in lobby worlds; only the nineteen ore blocks are removed. HiddenOre 1.6.3 is a young
  but active GPL-3.0 plugin (VolmitSoftware/HiddenOre).
- The primary world `world` is only the datapack host under `/data/world`; it is non-playable, and
  its access denial and first-spawn-to-`community` behaviour must be proven by the beta probes.
- The `lobby-strip` data pack turns off dungeon monster rooms globally, so `farm_s1*` loses dungeon
  spawners and loot chests. It keeps villages, mineshafts, fortresses, bastions, trial chambers,
  ancient cities and end cities.
- NoCure blocks zombie-villager curing in every world, with no world filter; farm villagers must come
  from generated villages or an admin, and curing discounts are unavailable.
- SpawnProtection 1.5 has no world filter and hardcodes some English player messages; its configurable
  messages are French.
- GravesX stores the whole inventory rather than keeping equipment on respawn, so a farm death is a
  corpse run; the rest of the grave rule is configured as described above.
- TownyChat 0.122 provides `/vchat` and `/nchat` with a 3-second spam delay; StringsModeration
  does not filter those two channels (TownyChat has no hook for it). Its `/channel` command
  overlaps Strings' `/channel`, so `/c` is the documented Strings command. Simple Voice Chat is
  not installed because it requires a client mod and UDP.
- LibertyBans 1.1.4 and the moderator role have not run on the beta yet: whether its mute blocks
  every Strings and TownyChat chat path, and whether the non-admin moderator can run the command
  set, are the beta probes in [the moderation runbook](../runbooks/minecraft-moderation.md). The
  punishment database lives on `minecraft-server-data`, which is in the `nodes-streaming` backup
  matrix (card #422).
- GrimAC runs its generated defaults and the Paper anti-xray / packet-limiter configs were loaded
  offline by Paper 26.3 build 277, but no cheat client, X-ray client or ping-flood probe has
  exercised them on the beta yet; those probes are in the chart README's beta checklist. Anti-xray
  engine mode 2 with `air` can show fake Nether ores in overworld stone and cost client FPS.
- The server-list ping still exposes version, protocol, MOTD and player counts, and blocking the
  client report UI absolutely needs a proxy or plugin; these are recorded limits. The MOTD shows
  the site URL as plain text only because vanilla server-list text has no clickable link.
- Requiring signed chat profiles refuses a client that cannot present a Mojang-signed profile;
  the beta matrix confirms a vanilla client and the optional Fabric/Prism pack can still chat.
- RCON is cluster-only: its Service is `ClusterIP` on 25575 (the LAN NodePort 30575 was removed by
  card #1701), the namespace NetworkPolicy admits only the backup pod on 25575, and administrators
  reach it through `kubectl port-forward`; Traefik and the Livebox stay clear of 30575/25575.
- The `minecraft-server-data` backup row is in the `nodes-streaming` matrix as described under
  [Backups](#backups), and the RCON `save-off`/`save-all flush`/`save-on` guard has run against the
  live beta server. The router forwards `25565/TCP` as the chosen direct beta front door; the
  outside account checks remain with card `/tasks/423`.
