# Minecraft server baseline — design

> **Kind:** design · **Status:** approved by the operator on 2026-12-16

## Why

The server is a shared long-lived home for the operator's streams: a private friends world,
a subscriber/VIP world, eventually a public world, and a seasonal farming world that resets
with Minecraft releases. People should be able to arrive without reading a wiki, keep a safe
home, lose nothing important, and yet need the farming world for real resources.

The server already exists as a repaired but deliberately stopped chart at
`cluster/helm/minecraft/minecraft-server` (`replicaCount: 0`, Paper, four pinned plugins,
a 20 GiB `local-path` world claim on `streaming`, an `IngressRouteTCP` on `25565`).
The old Longhorn world was lost with the disk; the beta world is new and will be reset
once the rules below are proven.

## Goals

- One Paper server with this game loop:
  - **Lobby worlds** (friends, VIP/subscriber, public/community) are permanent safe worlds:
    no PvP in the wilderness or in claims, PvE death possible but only a respawn, PvP-free
    building on claimed plots, stripped of resource shortcuts.
  - **Farming world** is seasonal: PvP in the wilderness, mobs/spawners allowed in personal
    claims, owner-only plot PvP toggle, corpse-run death, and the source of blocks,
    resources, mob farms and villagers. A new world starts per season, empty for every
    player; resources flow one way to the lobby worlds.
- A player can live alone in a small safe town; joining a larger town is voluntary.
- Players cannot be forced out and robbed by a mayor; voluntary leaving hands the plot
  and what is on it to the town as an understood cost.
- The map stays bounded and the world border only grows, never shrinks, within a map's life.
- No required client mods by default. Optional client-side mods for ease of use and accessibility
  are accepted and encouraged; the server stays fully playable on a vanilla client. A specific
  client-side mod or modpack may be made required only under an explicit operator waiver
  recorded before adoption; server-side plugins and datapacks stay the default.
- No economy plugin: Towny runs with `using_economy: false`.
- **Beta is whitelist-only.** The vanilla server whitelist stays enforced from the first start through the beta: no unlisted account can join, including viewers who have not been manually approved from Discord. Whitelist is server-wide; the friends world stays permission-gated even for whitelisted viewers/VIPs. Public access is a later, explicit operator change, never a default.
- **Player-facing server content is French.** Everything a player sees in-game is in French: plugin language/locale and message files (Towny `fr-FR`, MailboxGUI French, spawn protection/grave/villager messages translated where configurable), server name/MOTD, world display aliases, plot messages, signs and rules. Internal world IDs, plugin config keys, code and repository docs keep their existing internal names so commands/config remain maintainable; a player never sees an English chat, GUI, death message or portal sign.

## Non-goals and anti-goals

- No client-side mod packs required by default; optional client mods for ease of use and accessibility are accepted and encouraged, with the server fully playable on vanilla. A required client mod/modpack needs an explicit operator waiver recorded before adoption. Server-side plugins/datapacks remain the default; a waived modded season is a separate decision.
- No Velocity proxy now; the single-server model stays. A later split into a proxy and
  separate Paper backends is possible but not part of this work.
- No PvP in lobby wilderness or lobby claims, and no one-sided (asymmetric) PvP anywhere.
- No custom Java plugin for owner-only attack, one-way inventory, or slow revert locking.
- No pre-built lobby map.
- No permanent automatic ruins from abandoned towns; slow revert erases abandoned claims.
- No economy, bank, taxes or upkeep.

## Constraints and verified starting facts

- Paper `26.2`; the server version is the chart's `env.VERSION`. Plugin releases pinned in
  `values.yaml` are checked against 26.2 before first boot.
- Existing plugins: Multiverse-Core, Multiverse-Portals, Multiverse-NetherPortals, LuckPerms.
- Multiverse has per-world `respawn-world`, `hunger`, `pvp` and `difficulty`; world access
  uses `multiverse.access.<world>` with `enforceaccess: true`.
- Towny supports 26.2, is open source, can run without an economy, has per-world
  `usingtowny`/`claimable`, plot claim caps, outposts, plot PvP toggles, and a native
  slow `revert_on_unclaim` from a pre-claim snapshot.
- Towny room for abuse exists in defaults: mayors can have `towny.claimed.owntown.*` access
  to residents' plots and can evict; the safer setting is `towny.claimed.townowned.*` for
  town-owned land only.
- Towny's `towny.wild.*` permission controls whether players can build/break in unclaimed
  chunks; without it only claimed plots are editable.
- The old world is gone; no migration is needed.

## Automation, in-game documentation and merged chat decisions (2026-12-16 amendment)

The operator asked that operating the server be automated as far as possible, that an agent be
able to send commands to it, and that map configuration plus in-game documentation (chat and
signs) be generated rather than hand-maintained. They approved a **LAN-only NodePort for RCON**
and asked that the settled `playful-wolf` party/chat decisions be merged into this branch before
the first server start.

### Agent command path: Paper RCON over a LAN-only NodePort

- Paper's built-in RCON is enabled through the itzg image variables `ENABLE_RCON=TRUE`,
  `RCON_PORT=25575` and `BROADCAST_RCON_TO_OPS=FALSE`. `RCON_PASSWORD` comes from the existing
  Kubernetes Secret `minecraft-rcon` key `password` through `secretKeyRef`; the chart renders no
  Secret and no literal password. A missing Secret or key stops the pod at
  `CreateContainerConfigError`, as for every other chart Secret.
- A separate Service `<fullname>-rcon` is the only NodePort (`30575` → `25575`). The game Service
  stays `ClusterIP`. RCON is never behind Traefik or an Ingress and the Livebox must never forward
  `30575` or `25575`. RCON is plaintext on the LAN and grants full console authority; the password
  is stored in the vault as `homelab-k8s-minecraft-minecraft-rcon` and in
  `~/.config/secrets/homelab.env` as `MINECRAFT_RCON_PASSWORD`, and rotates by updating both plus
  the Secret and restarting the pod.
- `hack/minecraft_rcon.py` implements the standard RCON packet client with no third-party
  dependency; `hack/minecraft_ops.py rcon "<command>"` sends one console command and prints the
  reply. Connection settings come only from `MINECRAFT_RCON_HOST` (default `192.168.1.46`),
  `MINECRAFT_RCON_PORT` (default `30575`) and `MINECRAFT_RCON_PASSWORD`; the password is never a
  command-line argument.
- `hack/minecraft_ops.py bootstrap [--dry-run]` sends the ordered RCON-safe generated lists:
  worlds, Towny worlds, `lp creategroup` for each role, then LuckPerms permissions. Individual
  command errors (such as re-creating an existing world) are reported and do not stop the run; a
  connection or authentication failure exits non-zero. Re-running converges the settings.
- Two lists stay player-run because of server API limits and are excluded from the RCON helper:
  `farm-spawn.txt` (Towny's `/townyadmin town new <name> npc` requires a Player sender) and
  `docs-signs.txt` (a vanilla `/setblock` acts in the sender's current Multiverse world, and
  console has no world selector for Multiverse worlds). An agent can still send any other RCON
  command directly.

### Single source of truth for the map and the guide

- `cluster/helm/minecraft/minecraft-server/automation/map.yml` owns the lobby list and aliases,
  role access, the farm season (`farm_s<season>`), the farm alias/spawn town and the border
  values. `python3 hack/minecraft_automation.py render` rewrites every dependent file:
  `bootstrap/{worlds,towny-worlds,luckperms,farm-spawn,docs-signs}.txt`,
  `config/plugins/Multiverse-Inventories/groups.yml`, `Multiverse-NetherPortals/links.yml`,
  `MailboxGUI/config.yml`, `GravesX/config/grave.yml`, `Strings/channels.yml`, the full
  per-lobby-world Ore-Control config tree, and the `config/datapacks/guide/` datapack. `check`
  fails when a generated file differs and runs in the test suite. A new season is a one-line
  `season` bump, `render`, and applying the regenerated bootstrap; no hand edits to the 369
  Ore-Control files or per-plugin world lists.
- `automation/guide.yml` owns the French player guide pages, welcome text and optional sign
  locations. The guide datapack registers scoreboard objectives `guide_joined` (first join) and
  `aide` (trigger), sends the welcome and clickable menu once per player, and serves pages with
  `/trigger aide` and clickable `/trigger aide set <page>` buttons. It uses only vanilla
  functions, no Java plugin. `config-copy` copies every datapack directory under `datapacks/`
  (`lobby-strip`, `guide`) into `/data/world/datapacks/<name>` on every pod start; the chat guide
  is therefore live from the chart with no RCON command.
- Signs are generated from `guide.yml` as `/setblock x y z <wood>_sign[rotation=N]{front_text:…}`
  with JSON text components. Coordinates are explicit because the safe spot at spawn depends on
  the generated map; the file is empty (`signs: []`) until the operator edits it, renders and has
  an in-game admin run each block in the named overworld. The agent edits `guide.yml` and renders;
  the in-game placement is the one step vanilla commands do not let RCON automate safely.

### Party and text chat decisions merged from `playful-wolf`

- The other session had no commits or edits; its settled decisions were folded into this branch:
  Donut Team 2.0.2 for parties/team chat, Strings 1.8.0 plus StringsModeration 1.8.0 for
  proximity-default text chat, whisper, world/global channels, broadcast and anti-spam, all
  player-facing config in French, and no Simple Voice Chat because voice needs a client mod and a
  UDP port (excluded by the no-required-client-mod rule).
- Donut Team is stripped to the party basics: levels, bank, shared chest, allies/enemies, stats,
  ally chat, update check, metrics, join/offline notifications and sounds are off; officer/member
  roles drop homes, bank, chest and diplomacy; homes are denied in LuckPerms for
  `viewer`/`vip`/`friend` (admin keeps the node for administration). Leaderboards have no switch
  and no admin board is created. Messages and menus are French, with disabled-feature messages
  left empty so no English default is sent.
- Strings' default channel is proximity (3D, 100 blocks, same world, priority 10). A per-world
  `monde_<id>` channel (scope exactly that world, priority 5) keeps world chat inside the current
  world, and `global` (priority 1) stays available; players switch with `/c <name>` (the
  documented Strings alias, because TownyChat's hard-coded `/channel` shares the name). Whisper
  (`/msg`, `/r`), `/ignore`, `/broadcast`, mentions, `/rules`, helpop and French join/leave text
  remain. StringsModeration enables cooldown (`3s`), repetition blocking, URL blocking with a
  small whitelist and banned-word filtering on proximity/world/global; bypass nodes are not
  granted. No resource pack or emoji pack is forced (`resource-pack: false`). Death messages stay
  Minecraft's translatable keys (`custom: false`) rather than fixed English plugin text.
- **Town and nation chat — TownyChat 0.122.** Pinned Towny 0.103.3.1 has no chat command; the
  separate TownyChat addon is installed for town/nation chat. `Channels.yml` defines only a
  permission-denied placeholder default (`general`) plus non-focusable `town` (`/vchat`) and
  `nation` (`/nchat`) channels. `/tc` and `/tchat` stay Donut Teams party commands, `/ac` stays
  Donut Teams ally chat and `/nc` is unused; the proposed `/tchat` remap from the earlier ruling
  was dropped because Donut Teams already owns that alias. `ChatConfig.yml` sets
  `modify_chat.enable: false` so TownyChat formats only TOWN/NATION and normal chat falls through
  to Strings; tags/formats are French and player messages use Towny's `fr-FR` keys. LuckPerms
  grants `towny.chat.town` and `towny.chat.nation` to every role and denies
  `towny.chat.general` for every role and `default`. Known limitation: StringsModeration's
  link/word/repetition filters cover Strings channels, while TownyChat has its own 3-second
  spam delay on town/nation chat.
- All four jars are pinned by exact URL in `env.PLUGINS` (now nineteen plugins), with managed
  French configs in the chart ConfigMap and contract tests for pins, features, channels,
  moderation, French text, no voice plugin and no forced resource pack.
- Moderation uses LibertyBans 1.1.4 (open source, Paper 26.2, French messages, no custom Java)
  behind a non-op `moderator` role for UUID-targeted ban/mute/warn/kick and Prism lookup/rollback;
  the report, evidence and appeal procedure is `docs/runbooks/minecraft-moderation.md`.

## Approaches considered

1. **Single Paper with Multiverse and Towny (chosen).** One JVM, one claim, one plugin set.
   World access is permission-based with hidden friends world, but the test matrix must
   prove a viewer/VIP cannot enter it by portal, command, respawn or Nether. No proxy.
2. **Velocity with separate Paper backends.** Stronger hard isolation and separate
   per-audience inventories, but more containers, more memory, more configs and a
   later rewrite of portals/data. Rejected now; possible later.
3. **GriefPrevention or Lands instead of Towny.** Towny is the better fit because it
   provides towns, plots, outposts, per-world PvP, resident progression tiers, and a
   built-in slow plot revert. GriefPrevention has no town tiers; Lands/economy plugins
   are heavier or paid and not needed.
4. **Custom plugins for asymmetric PvP, escalating protection and one-way extraction.**
   Rejected by operator rule: prefer well-maintained plugins/config and keep control.

## Worlds and progression

### World set

- **Friends** — permanent lobby world; private to the friends group.
- **Public/community** — permanent lobby world; eventually open to the public.
- **VIP/subscriber** — permanent lobby world for the subscribers/VIP role.
- **Farm seasons** — disposable farm worlds, one per season (`farm_s1`, `farm_s2`, ...),
  reset on a Minecraft patch/season decision. The beta map may be reset freely.
- Each overworld gets its own Nether/End pair via Multiverse-NetherPortals; never link a
  lobby Nether/End to the friends or farm worlds. Per-world death in Nether/End respawns in
  that map's overworld (`respawn-world`). Nether is 1:8 coordinate scaling; border scale is
  per dimension.

### Lobby resource stripping

Lobby world generation (overworld, Nether, End) removes everything that shortcuts
progression:

- ores, naturally generated loot chests, spawners, villages, trial chambers, dungeons,
  mineshafts, strongholds, fortresses, bastions, end cities and similar loot structures;
- zombie-villager spawning and curing, so no villager or trading hall can be obtained in
  the lobby; the farm world is the only villager source;
- keep wood, stone, dirt, sand and basic natural terrain so a player can make wooden/stone
  tools, chests and minimal shelter;
- set Multiverse `hunger: false` in lobby worlds; players do not need food there.

The stripping is **per-world where the stock plugins allow it, plus one small global
feature data pack**, not a full per-world worldgen data pack (Minecraft loads worldgen
data packs from the primary save shared by every Multiverse world, so a global strip
would strip the farming world too):

- **Structures:** create every lobby world (all three dimensions) with Multiverse's
  `--no-structures` flag, so villages, trial chambers, mineshafts, strongholds,
  fortresses, bastions, end cities and every loot-bearing structure are off in lobby
  worlds only; the farm worlds keep vanilla structures.
- **Ores:** a maintained per-world ore-control plugin (Ore Control, verified for 26.2)
  disables all ore generation in lobby worlds only; farm worlds keep vanilla ores.
- **Dungeons (monster rooms):** the one global server-side feature data pack disables
  the dungeon feature everywhere, because no maintained plugin found can remove it per
  world. Accepted cost: farm worlds also lose dungeon spawners/loot chests; they keep
  villages, mineshafts, fortresses, bastions, trial chambers, ancient cities and end
  cities as resource/spawner sources. A later per-world dungeon control may replace this.
- **Villagers:** NoCure 1.2.1 blocks zombie-villager curing globally (lobby has no
  villages from `--no-structures`; farm keeps natural villages; curing discounts are
  lost in farm too); recorded as the plugin's limitation.

It is not a custom Java plugin.

### Farming season loop

- Farm worlds are PvP wilderness, with PvE and mob spawning everywhere; personal claims
  may contain mob farms/spawners.
- Farm inventory is separate from lobby inventory through Multiverse-Inventories
  (inventory, ender chest and stats). Each season uses a fresh world name/group so every
  player starts with empty farm inventory and fresh Towny claims.
- One-way extraction through MailboxGUI: a farm-world player may send a package to
  themself, but may not open their mailbox; in lobby worlds a player may open the mailbox
  and receive packages, but may not send. LuckPerms world contexts enforce the permission
  split, with physical mailboxes only in lobby worlds. Test self-addressed packages and
  that the farm cannot withdraw or send from lobby.
- A mailbox must not let a player open old stock in the farm world; no ender chest sharing
  between groups. Test current Multiverse-Inventories release for its reported group-swap
  bug before trusting it.

### World borders

- Every world has a border; border only grows within a map's life. A new seasonal farm
  world is a new map and starts at the base again, not a shrink.
- `B0 = 2000` blocks radius for a persistent world (tunable).
- `P*` = peak active players seen in the world in a rolling 30-day window, watermark never
  decreases. `A*` = peak claimed townblocks in the world, watermark never decreases.
- `B_target = min(Bmax, ceil(B0 + 64*sqrt(P*) + 16*sqrt(A*)))`; `Bmax` configurable,
  starting at 6000. Effective border `B_new = max(B_current, B_target, B_manual)`.
- Apply per dimension: Nether radius `ceil(B / 8)` (1:8 scaling), End radius `B`.
- Towny does not change borders; apply manually at threshold crossings or with an
  operations script outside the server. An in-game automatic border adjuster would be a
  custom plugin and is not part of this design.

## Land: Towny rules

### Towns and plots

- **Every player gets their own solo town by default.** Joining another player's town is
  voluntary. No mayor sits above a player's own town; their home is their plot.
- Residents can own resident plots in a town; town-owned plots hold roads, spawn and
  public land. The owner controls their plot; outsiders cannot build, break, use containers
  or switches by default.
- Tiers and claim caps, with `R` residents and tier index `n`:
  - `R_n = n(n + 1) / 2`: Settlement 1, Hamlet 3, Village 6, Town 10, City 15,
    Metropolis 21, Megalopolis 28.
  - `C(R) = 8 + 4R + floor(R^2 / 16)` townblocks (1 townblock = one 16×16 chunk column).
  - Home reserve convention `4R` townblocks (4 per resident); common pool
    `8 + floor(R^2 / 16)` (must be at least 8).
  - Outposts: `O_n = 1 + floor((n - 1) / 2)` (at least one, so every town can protect its
    own Nether portal): Settlement 1, Hamlet 1, Village 2, Town 2, City 3, Metropolis 3,
    Megalopolis 4. Each outpost starts as one detached townblock and still consumes `C(R)`.
- Configure Towny levels to apply these caps at the tier thresholds; Towny enforces the
  total, while the 4-per-resident home reserve is a town convention, not enforced per plot.
- Outpost and distance safeguards: `min_plot_distance_from_town_plot: 5` (same-nation
  exemption is what lets road towns meet; keep the buffer for different towns),
  `min_distance_from_town_homeblock: 5`, `min_distance_for_outpost_from_plot: 5`,
  `max_distance_for_outpost_from_town_plot: 32`, `limit_outposts_using_town_and_nation_levels:
  true`, `allow_outposts: true`.
- **War disabled:** `new_world_settings.pvp.war_allowed: false` and
  `/townyworld toggle warallowed false` in every world; do not install SiegeWar or the
  event-war add-on. PvP settings remain separate from war.
- **No economy:** `using_economy: false`; no taxes, bank, upkeep, sale prices. Plot
  transfers at zero price are used for moves; test they work without an economy.

### Roads and claims

- Road blocks inside towns are town-owned plots with outsider build/destroy denied and
  passage allowed. Towny has no special road plot type.
- Between towns each town claims its own side toward the other; claims are contiguous.
  Same-nation towns may meet despite the 5-chunk buffer. Gaps stay wilderness and are
  cheap, community-built roads with Prism rollback only; never put rare blocks there.
- Rare blocks and valuable builds live only inside claimed plots.
- Outpost blocking is limited by the outpost cap, the 5-chunk separation and the 32-chunk
  maximum distance from the town's own claims; any remaining conflict is player politics
  or admin mediation, with war and overclaiming disabled. Set
  `being_overclaimed_allows_other_towns_to_steal_land: false`.
- Nether/End: enable Towny per world (`usingtowny` and `claimable`), with outpost limits
  shared across worlds. A town seeds a detached Nether/End claim with an outpost, then
  expands contiguously; it counts against `C(R)`. Claimed portals/tunnels follow the same
  permission rules; unclaimed Nether/End is wilderness (PvP on in farm, off in lobby).

### Mayor, leaving, eviction and ownership

- Mayors get town-owned plot permissions (`towny.claimed.townowned.*`), not resident-plot
  access (`towny.claimed.owntown.*`). Remove resident-plot unclaim, eviction, town delete
  and `plot asmayor` from normal mayors; forced eviction/town deletion remains admin-only.
- Voluntary leaving: `/town set mayor <resident>` transfers the town first (the target must
  be a resident; if there is none, invite one or an admin reassigns/seals). The outgoing
  mayor then uses `/town leave`.
  Leaving releases resident plots to the town as-is; the mayor/remaining inhabitants may
  use what was left there. This warning is stated when joining a town.
- Plot transfers use `/plot forsale <price>` and `/plot claim` at price 0 so protection is
  never lost in the gap. Unclaim is admin-assisted only when cheating/abuse or dormancy
  requires it.
- Residents' plots are private from the mayor; only the plot owner (and those trusted on
  that plot) can open containers and modify blocks.
- Inactive residents/towns: use Towny's inactive-resident/deletion settings and mayoral
  succession with a long grace (target: freeze/no expansion while inactive, then cleanup
  around 90–180 days; exact stock keys and auto-delete behaviour proven in beta). No
  custom plugin. Before any forced town cleanup, the Towny deletion/revert path is what
  removes contents; never leave chests in unprotected wilderness.
- Abandoned homes: plots are reclaimed by slow `revert_on_unclaim` (Towny's pre-claim
  snapshot); contents disappear with regeneration. No permanent automatic ruins.
  History is kept off the live claim system (screenshots/schematics or a small number of
  deliberate admin monuments) so build-leave-repeat cannot fill the map with protected
  ruins.

### Slow revert

- Enable native `revert_on_unclaim`, slow speed, never instant wipe. It reverts an
  unclaimed plot to its pre-claim snapshot.
- Stock Towny has no native "cannot claim until fully reverted" lock; a fast re-claim can
  interrupt the revert. The operator accepts that race as marginal. Configure
  `block_ignore` / `block_whitelist` so valuable blocks, containers and rare items do not
  survive unclaim; test that a chest disappears rather than dropping loot.
- Verify whether resident-leave → town-owned plot triggers revert; if stock does not,
  leaving simply hands the plot back as-is as decided, and the mayor may unclaim to start
  revert.

## PvP, death and protection

### Lobby worlds

- World PvP off and plot PvP off: lobby claims are always PvP-free; the earlier plot PvP
  toggle is for farm only.
- Plot protections: owner-only build/destroy/use; outsiders denied; fire and explosion
  flags off; mob griefing off; enderman protection; crop trampling off.
- PvE and self-inflicted death remain possible outside protected plots; `keep_inventory`
  per lobby world means death costs only the respawn (items and XP kept). No grave in
  lobby worlds.
- Lobby wilderness is non-editable: deny `towny.wild.*` through LuckPerms world contexts
  in lobby worlds; allow it in farm worlds. Players build only inside Towny claims in the
  lobby.

### Farm worlds

- Wilderness PvP on; plot owner toggles PvP on their own plot (`/plot toggle pvp`).
  PvP inside a toggled plot is symmetric. Mobs and spawners allowed inside personal
  claims; owner-only build/break/use; fire/explosion defaults off for temporary homes,
  owner can enable per plot if wanted.
- **Death:** `keep_inventory` off; owner-only grave, no killer access, no expiry, safe
  relocation from lava/void, no `/grave tp`. On respawn the player keeps armour, weapons
  and tools; loses half the XP; everything else waits in the owner-only grave.
- **Spawn protection:** SpawnProtection (GPL-3, 26.2), PvP-only, fixed 120–180 s after
  respawn, `restart-when-dying: true`, protection ends on attacking, PvP-only so PvE and
  environment can still kill; no escalation. A one-hour escalation is rejected as
  exploitable and unsupported by maintained plugins without custom code; if repeated
  killing becomes a problem, replace with PvPManager anti-kill-abuse (never stack both).
- Farm spawn is an admin-owned Towny claim so nobody can place lava, traps or blocks
  around respawn; grave blocks protected; Prism logs rollback/evidence.
- Respawn in Nether/End returns to that farm map's overworld; farm-inventory rules keep
  equipment in the seasonal inventory rather than leaking to lobby.

### Death summary

| World | PvP | On death | Penalty |
|---|---|---|---|
| Lobby | Off in wilderness and claims | `keep_inventory` | Respawn only |
| Farm | Wilderness on; plot owner may enable | Owner-only grave + keep armour/weapons/tools | Half XP + corpse run |

## Plugin and data stack

Server-side only, no client mods:

- Multiverse-Core, Multiverse-Portals, Multiverse-NetherPortals (existing).
- LuckPerms (existing): roles/groups, world contexts for access and `towny.wild.*`.
- Towny: claims, tiers, outposts, PvP, no economy, no war.
- Prism: block/container logging and rollback.
- SpawnProtection: fixed PvP respawn protection in farm worlds.
- One maintained grave plugin for the farm death rule: candidate GraveChestNO
  (26.2, owner-only, lava/void relocation, XP percentage/expiry) or GravesX; exact jar
  verified before first boot. If no maintained plugin satisfies keep equipment + half XP +
  owner-only grave, adjust to the closest achievable rule (test, do not write custom code).
- Multiverse-Inventories: separate farm/lobby inventory groups.
- MailboxGUI: one-way farm→lobby extraction via `/mb send package` / `/mb open`.
- Worldgen datapack: lobby stripping and villager removal; server-side, versioned with the
  chart/config.

Backups: add `minecraft` to the backup coverage matrix (`cluster/helm/backup/values.yaml`)
with measured size; existing mc-monitor only reports ping.

TPS/MSPT metric source (card #1698, decided 2026-12-17): use the server-side
**TickScope 2.1.1** plugin (GPL-3.0-or-later, <https://github.com/gzimbric/TickScope>),
pinned in the chart's plugin manifest with its SHA-256 and managed config. It exposes
`mc_tps{window=...}`, `mc_tick_duration_seconds{statistic=...}` and the cumulative
`mc_tick_time_seconds_bucket` histogram on a pod-only HTTP listener at `0.0.0.0:9101/metrics`
(no Service or Ingress; the NetworkPolicy admits only the Prometheus server pod). `mc-monitor`
stays on `8080` for the server-list health and response metrics. Paper-bundled spark remains
the manual `/spark` profiler but has no Prometheus endpoint, so spark-only cannot feed the
TPS/MSPT views and alerts of card #420; a JMX exporter sidecar covers JVM metrics but not the
tick loop; `sladkoff/minecraft-prometheus-exporter`'s last release (v3.1.2, 2025-02-13)
predates Paper 26.3; no custom Java plugin is written.

## What is left to the builder

- Verify exact plugin releases for Paper 26.2 and pin them in `values.yaml` with Renovate
  annotations where URLs are not managed; check Towny version/keys and SpawnProtection
  config defaults; prove MailboxGUI self-send and one-way split; prove grave rule and
  SpawnProtection PvE/TNT/lava behaviour.
- Build the chart/config delivery layer: plugin jars, Towny `config.yml`/`townyperms.yml`/
  world settings, Multiverse world creation/links, worldgen datapack, LuckPerms contexts,
  MySQL/SQLite storage choice for Prism/Towny in the 20 GiB claim or external database.
- Run the beta test matrix: friend isolation (viewer/VIP cannot enter friends world by
  portal/command/respawn/Nether), lobby resource stripping, one-way mailbox, farm
  reset with fresh inventory/claims, slow revert and rare-block disappearance, mayor
  cannot access resident chests, outpost distances, world-border watermarks, death rules,
  and spawn/trap protection.
- Add the backup row, docs page (`docs/how-it-works/minecraft.md` or equivalent), nav and
  checks, then set `replicaCount: 1` only after the security/anti-grief/backup gate is met
  (card #423 keeps the router port closed until then).
