# minecraft-server

A Paper Minecraft Java server (`ghcr.io/itzg/minecraft-server`) with an
`itzg/mc-monitor` sidecar that serves Prometheus metrics, on a world claim the
chart creates.

The live Application is `cluster/argocd/projects/minecraft/minecraft-server.yaml`.
The contract this chart is held to is [`docs/charts/README.md`](../../../../docs/charts/README.md).

## State: the server is intentionally off

`replicaCount: 0`, and it stays `0` until the beta gate passes: the beta
verification matrix and card #423 must be accepted first. Card #423 holds the
rule that port `25565` stays closed at the router until anti-cheat, anti-grief
and backup are accepted, but that rule is not applied: the router forwards
`25565/TCP` today (measured 2026-12-10, see below), and only `replicaCount: 0`
keeps nothing answering. The baseline plugin/config stack described below is in
place, but none of it has run on the cluster yet; set `replicaCount: 1` only
after the gate, not before.

While it is off, ArgoCD reports the Application as **Progressing**, not
`Healthy`: the claim is `WaitForFirstConsumer`, so `minecraft-server-data` stays
`Pending` until a pod uses it. That is the expected state of this chart, not
drift — the Application is `Synced` against `develop`, and the Deployment is at
0/0.

The claim is also not in the backup matrix yet. Adding the
`minecraft-server-data` row while the claim is `Pending` would make
`cluster/helm/backup/files/prepare.py` fail with
`no directory matching *_minecraft_minecraft-server-data` and break the nightly
`nodes-streaming` job. Add the row under `nodes.streaming` in
`cluster/helm/backup/values.yaml` **after first boot**, once the claim binds and
the measured size and actual plugin SQLite paths exist (Task 7 Step 5).
[`docs/how-it-works/backups.md`](../../../../docs/how-it-works/backups.md) names
`minecraft-server-data` as not-backed until then, and card `/tasks/422` adds the
row and removes the table entry.

The `IngressRouteTCP` is kept exactly as the live object has it — Traefik's `mc`
entryPoint, `HostSNI(*)`, this chart's Service, and no middleware. The house router
forwards `25565/TCP` to `192.168.1.46` today (measured 2026-12-10), so the port is
reachable from the internet; with `replicaCount: 0` nothing answers on it. An HTTP
`lan-only` middleware does not apply to a TCP router, so the route's presence is not
a gate, and nothing else gates the port: card #423 holds the rule that `25565`
stays closed at the router until anti-cheat, anti-grief and backup are accepted,
and that rule is not applied.

## What it renders

| Object | Name |
|---|---|
| Deployment | `<fullname>` (init `config-copy`, the server, and the `-monitor` sidecar) |
| ConfigMap | `<fullname>-config`, the managed `config/` tree |
| Service | `<fullname>`, ClusterIP, port `25565` |
| ServiceAccount | `<fullname>`, token not mounted |
| PersistentVolumeClaim | `<fullname>-data`, `local-path`, `20Gi` |
| IngressRouteTCP | `<fullname>-public`, entryPoint `mc` |

Nothing here is exposed over HTTP.

## Plugin stack, verified for Paper 26.2

Every plugin is pinned to an exact release URL in `env.PLUGINS` (no `latest`,
no floating tag) and was checked against Paper 26.2 on 2026-12-16:

| Plugin | Release | Role |
|---|---|---|
| Multiverse-Core | 5.8.3 | per-world maps and access |
| Multiverse-Portals | 5.3.0 | portal destinations |
| Multiverse-NetherPortals | 5.1.0 | Nether/End links |
| Multiverse-Inventories | 5.3.7 | separate lobby/farm inventories |
| LuckPerms | 5.5.96 | groups and world contexts |
| Towny | 0.103.3.1 | claims, plots, tiers, slow revert |
| Prism | 4.5 (paper) | block/container logging and rollback |
| SpawnProtection | 1.5 | PvP-only respawn protection |
| MailboxGUI | 6.1.0 | one-way farm→lobby packages |
| GravesX | 2026.4.9.3 | owner-only farm graves |
| NoCure | 1.2.1 | blocks zombie-villager curing in the lobby |
| WorldEdit | 7.4.6 | WorldGuard dependency |
| WorldGuard | 7.0.19 | farm-world `blocked-cmds` filter for `/mb register` |
| Ore-Control | 2026.08.23 | disables all ores in the nine lobby worlds only |

**Lobby stripping (per-world where possible).** All nine lobby worlds
(`friends`, `community`, `vip` and their `_nether`/`_the_end`) are created with
Multiverse-Core 5.8.3 `--no-structures` in `bootstrap/worlds.txt`; farm worlds
keep structures. Ore-Control 2026.08.23 disables every vanilla ore placed
feature through per-world configs under
`config/plugins/Ore-Control/data/configs/<lobby-world>/` (only the nine lobby
directories exist, so `farm_s1*` keeps default ores). Ore-Control 2026.08.23 is
the latest release; its jar selects `NMSReplacer_v26_1_base` for versions newer
than 26.1.2 (so Paper 26.2) and logs a newer-than-built warning, to verify on
the first beta boot. One minimal 26.2 data
pack, `config/datapacks/lobby-strip`, is copied to the primary world's
`/data/world/datapacks/lobby-strip` on every pod start (idempotent) by the
`config-copy` init container: Paper loads worldgen datapacks globally from that
save, so it neutralises the `monster_room` dungeon feature everywhere. Accepted
farm cost: `farm_s1*` loses dungeon spawners and chests; it keeps villages,
mineshafts, fortresses, bastions, trial chambers, ancient cities and end cities
as sources. Any lobby world already generated without these settings must be
reset and rescanned. Ore-Control's per-world configs use the inner path
`world/minecraft`; that its semantics are identical for the Nether and End
dimensions is unverified until the beta checks fresh chunks there (see the
beta checklist).

**Primary world `world` (non-playable datapack host only).** Paper creates
`/data/world` as its primary save, and Minecraft loads worldgen datapacks (such
as `lobby-strip`) from that save for every Multiverse world; the save is also
auto-imported by Multiverse as the world named `world`. It is **not playable**:
it is not a lobby, has no Towny rules, claims, border, keep-inventory or grave
protection, and must never be a player spawn or destination. The managed
`config/plugins/Multiverse-Core/config.yml` sets the verified Multiverse-Core
5.8.3 keys `world.enforce-access: true`, `spawn.first-spawn-override: true` and
`spawn.first-spawn-location: community` (the 5.8.3 defaults are `false`,
`false` and empty; `community` is the default `w` destination world name).
`bootstrap/luckperms.txt` explicitly denies `multiverse.access.world` for
`viewer`, `vip`, `friend`, `admin` and `default`; no role gets
`multiverse.access.*`, and every whitelisted player must be assigned exactly
one role group, never left in the default group. `bootstrap/worlds.txt`
re-asserts those config values and adds defense-in-depth to `world` (French
alias "Monde technique (hors jeu)", PvP off, hunger off, respawn-world
`community`, `keep_inventory true`), so an accidental entry cannot become a
vanilla PvP spawn. **The operator must never grant `multiverse.access.world`,
`multiverse.access.*` or teleport players to `world`; admin work there is
console-only.** Run `bootstrap/worlds.txt` before adding any account to the
whitelist or letting any player join: `community` exists only after that list
creates it, and until then `spawn.first-spawn-location` cannot resolve, so a
first join would fall into `world` (and a returning player keeps their last
world, so reset that player's data or move them out if it ever happens). Beta
probes: `/mv config enforce-access` shows `true`, `/mv config
first-spawn-location` shows `community`, a new test account lands in
`community`, and `/mvtp world` is refused for every player role.

**Grave rule adjustment.** The approved rule is owner-only, no killer access,
lava/void-safe relocation, configurable expiry, no `/grave tp`, and keep
equipment with half XP lost. GraveChestNO 1.4.0 was considered, but its
download is Spigot-only and its KILLER access mode gives the killer loot; the
maintained GravesX jar has an immutable Modrinth release URL and can be
configured for `protection.enabled: true`, `protection.time: -1`,
`open.owner: true`, `open.killer: false`, `open.other: false`,
`teleport.enabled: false`, `placement.void: true`, `placement.lava-top: true`
and `placement.lava-smart: true`. GravesX has no per-slot
keep-armour/weapons/tools-on-respawn switch: it stores everything in the
owner-only grave, so the closest achievable rule is the full inventory in the
grave plus `experience.store: 0.5` (half the XP kept in the grave, the rest lost).
Task 5 owns the real `GravesX/config/grave.yml` values and must verify the rule
on the beta server.

**Physical mailbox enforcement (load-bearing beta gate).** MailboxGUI 6.1.0
has no world-aware permission or config for player physical mailboxes:
`mailboxgui.player.use` defaults to `true` for every player in the plugin
`plugin.yml`, and that one shared node gates both the allowed farm `/mb send
package` and `/mb register` (physical mailbox registration). Denying it in the
farm worlds would break the required farm send command, so the plugin-level
split cannot close registration. WorldGuard 7.0.19 (with WorldEdit 7.4.6) is
pinned for its global `blocked-cmds` flag on the three `farm_s1*` worlds in
`bootstrap/worlds.txt`, blocking every MailboxGUI register/admin-register
alias; lobby worlds are unrestricted, so physical mailboxes remain lobby-only
while commands keep the one-way split. The block list covers the English and
French command roots (`mb`, `mailbox`, `mailboxgui`, `boîteauxlettres`, `bal`,
`mba`, `mailboxadmin`, `boîteauxlettresadmin`, `bala`) and their
`register`/`inscrire`/`admin`/`administration` forms; WorldGuard stores flags
per world under `/data/plugins/WorldGuard/worlds/<world>/`, so every new
season world `farm_sN` (including `farm_sN_nether` and `farm_sN_the_end`)
needs the same `/rg flag` commands from `bootstrap/worlds.txt`. Public access
mailboxes, Post Office NPCs and the starter mailbox kit are also
disabled/denied in the MailboxGUI config and LuckPerms bootstrap. The two live
mailbox denial probes — lobby `/mb send package` refused, and farm `/mb open`
refused plus physical mailbox registration refused while `/rg flags -w farm_s1
__global__` lists the 38-entry `blocked-cmds` — are **load-bearing beta gate
items, not optional checks**: if any of them fails, keep `replicaCount: 0` and
fix the filter before opening the beta, because the fail-open
`mailboxgui.player.use` default leaves stock readable in the farm otherwise.

**Villager block.** NoCure 1.2.1 is a Paper 26.2 plugin that blocks curing a
zombie villager. Its jar has no world filter and its config only holds
`notifications`, so curing is blocked in every world including `farm_s1`
(recorded limitation: farm villagers must come from generated villages or an
admin). Lobby villages are removed by `--no-structures`; no villager or trading
hall can be obtained in the lobby worlds.

### Death, graves and spawn protection

**Lobby worlds keep inventory.** `bootstrap/worlds.txt` sets the vanilla 26.2
`keep_inventory` gamerule per world through Multiverse-Core 5.8.3
`/mv gamerule set keep_inventory true <lobby>` for all nine lobby worlds and
`false` for the three `farm_s1*` worlds. Verified from decompiled
`GameruleCommand` (`<gamerule> <value> [worlds|*]`, permission
`multiverse.core.gamerule.set`) and the 26.2 gamerule ID `keep_inventory`.
Lobby death costs only the respawn; GravesX also skips grave creation when
`keep_inventory` is on, and its world filter lists only `farm_s1`,
`farm_s1_nether` and `farm_s1_the_end`.

**Farm grave rule (adjusted).** GravesX 2026.4.9.3 lives at
`config/plugins/GravesX/config/` (`grave.yml`, `config.yml`,
`language/fr-FR.yml`); the generated `grave.yml` is delivered in full. It has
no per-slot keep-armour/weapons/tools-on-respawn switch: everything on the
player drops into the grave. The closest maintained rule is therefore the whole
inventory (including armour, weapons and tools) stored in a grave that lasts
forever (`grave.time: -1`), locked forever to its owner
(`protection.enabled: true`, `protection.time: -1`, `open.owner: true`,
`open.killer: false`, `open.other: false`), with void/lava-safe placement
(`placement.void`, `lava-top`, `lava-smart` true), no GUI teleport
(`teleport.enabled: false`, and `graves.teleport.command` denied for every role
in LuckPerms) and `experience.store: 0.5` with `store-in-grave: true`. Verified
semantics: the plugin zeroes dropped XP and stores `floor(total XP points ×
0.5)` in the grave; the other half of XP points is lost, not dropped. On
respawn the player keeps nothing in inventory and must open the owner-only grave
to recover the items plus that half of the XP points; the grave protects the
remaining half from loss. Anti-grief hardening verified from decompiled
`BlockBreakListener`, `BlockPistonExtendListener` and `BlockEntityExplodeListener`:
`grave.break: false` cancels player block breaks, `drop.piston-extend: false`
cancels piston extend/retract of a grave, `drop.auto-loot.enabled: false` and
`drop.auto-loot.break: false` disable sneak auto-loot, `grave.explode: false`
stops explosions breaking a grave and `drop.explode: false` / `drop.break: false`
ensure any destroyed grave is removed without dropping its contents into
unclaimed farm wilderness. The owner still opens and loots the grave normally by
right-click (`PlayerInteractListener` → `openGrave`); normal opening is unaffected.
Residual risk: `replace-oldest: false` means a 19th death cannot create a grave
and `failure-keep-inventory: true` keeps the inventory, so no grave-loot drop is
left in the wilderness. This adjustment and its cost (no keep-on-respawn of
equipment; respawn is a corpse run) are recorded for the beta review.

**SpawnProtection 1.5 (PvP-only, fixed 180 s).**
`config/plugins/SpawnProtection/config.yml` is the full generated schema with
`protection.default-seconds: 180` (inside the required 120–180 s window),
`restart-when-dying: true`, `mob-protection.enabled: false` and
`mob-protection.on-death: false` (its mob shield is the only PvE-blocking
feature, so PvE, TNT and lava still damage), `claim.enabled: false` (the daily
claim would add 1800 s), tab-list and proximity warnings on, and no daily claim
or escalation/kill-count option (none exists in 1.5). No PvPManager jar is
installed. SpawnProtection has **no world filter**, so its PvP-only protection
applies in every world; lobby PvP is off through Towny world settings, so it is
harmless there. Configurable `messages.*` are French.

**Farm spawn admin claim.** `bootstrap/farm-spawn.txt` is an operator-run,
never auto-executed list: an in-game admin at `farm_s1` spawn creates the
NPC-owned town `spawn_ferme` with `/townyadmin town new spawn_ferme npc`
(verified `TownyAdminCommand.parseAdminNewTownCommand`: an NPC mayor is only
created when the sender is a player), claims the ring of town-owned plots with
`/townyadmin set plot spawn_ferme rect 4` (verified `adminSetPlot`), then sets
the spawn plot flags (`/plot toggle pvp|fire|explosion off`, `mobs on`,
`/plot set perm outsider|ally|nation … off`) and verifies with `/plot perm` and
`/town spawn_ferme`. Towny plot defaults in `settings/config.yml` are PvP,
fire and explosion off, mobs on (farm plots allow mobs/spawners), resident-plot
town/ally/outsider build/destroy/item_use/switch denied (owner-only plus
explicit plot trust), and town plots residents-allowed / outsiders-denied.
LuckPerms grants `towny.command.plot.toggle.pvp` only in farm-world contexts
and denies it in all nine lobby worlds.

**French text and hardcoded English gaps.** GravesX ships a managed
`config/language/fr-FR.yml`, sets `settings.language.default: fr-FR`, and
translates its visible hologram, compass, obituary, head, zombie and GUI text.
SpawnProtection configurable `messages.*` are French, but SpawnProtection 1.5
hardcodes many English player messages in `ProtectionListener` and
`SpawnProtectionCommand` (PvP attack warnings, `/spawnprotection` replies); it
has no locale file or keys for them, so those hardcoded English strings cannot
be translated in config and are recorded as a gap for Task 7 beta review.
NoCure 1.2.1 likewise hardcodes an English notification line, kept off operators
so players never see it. Any remaining English plugin output observed in the
Task 7 French beta pass is recorded there rather than ignored.

## Managed config delivery

`config/` is the only source of managed server files. The chart renders each
file as a key in `<fullname>-config`; because a ConfigMap key cannot contain
`/`, the key is the path with `/` replaced by `-` and the volume's `items`
list restores the directory tree at `/config-template`. A pod annotation
`checksum/config` is the sha256 of the ConfigMap template, so changing a
managed file rolls the pod.

The `config-copy` init container (`busybox:1.38.0`, pinned; script at
`files/config-copy.sh`, inlined into the container args because Helm lint
refuses `.sh` under `templates/`) runs as root only to `mkdir`, `cp` and
`chown 1000:1000` each copied file and its managed directories. It copies only the files in `/config-template` and never runs a
recursive copy or `chown -R /data`, so world region files, plugin databases
and unmanaged files in `/data` survive a restart. It drops all capabilities
except `CHOWN`, `FOWNER` and `DAC_OVERRIDE`, with `allowPrivilegeEscalation:
false`, `readOnlyRootFilesystem: true` and the runtime seccomp profile. The
server container still mounts only the world claim at `/data`.

The files under `config/` carry the managed Multiverse-Core primary-world
config, the managed plugin configs, the per-world Ore-Control lobby configs,
the GravesX config and French locale, and the minimal `lobby-strip` datapack.
No placeholder config remains. The complete baseline rules are on
[`docs/how-it-works/minecraft.md`](../../../../docs/how-it-works/minecraft.md).

The `config-copy` init container is idempotent: it overwrites every managed
file (including `plugins/Multiverse-Core/config.yml` and
`world/datapacks/lobby-strip/*`) on every pod start, and never touches region
files or plugin databases. `/data/world` is the primary save and the global
datapack host, and its game world `world` is non-playable; never grant access
to it or teleport a player there.

## Bootstrap commands (operator-run, never auto-executed)

The four files under `bootstrap/` are command lists, not init jobs; the chart
never runs them.

- `bootstrap/worlds.txt` — run once from the server console after the first
  start has generated the plugin configs, and **before adding any account to
  the whitelist or letting anyone join** (until `community` exists, first
  spawn cannot resolve and a new player would stay in `world`). It re-asserts
  the managed Multiverse-Core config (`enforce-access true`,
  `first-spawn-override true`, `first-spawn-location community`), locks down
  the non-playable primary world `world` (French alias, PvP/hunger off,
  respawn `community`, `keep_inventory true`), creates the twelve playable
  worlds (nine lobby worlds with `--no-structures`, three farm worlds), the
  French display aliases, per-base respawn worlds, Nether/End links, initial
  world borders, per-world `keep_inventory`, and the WorldGuard `blocked-cmds`
  filter on the three `farm_s1*` worlds. Re-running a create on an existing
  world reports an error and changes nothing. Verify links with `/mvnp list`
  and the primary-world settings with `/mv config enforce-access`,
  `/mv config first-spawn-override` and `/mv config first-spawn-location`.
- `bootstrap/towny-worlds.txt` — run once on the console after Multiverse has
  created the worlds: enables Towny and claims per world, disables war, enables
  `revertunclaim`, sets PvP off in the nine lobby worlds and on in `farm_s1*`.
- `bootstrap/luckperms.txt` — create the `viewer`, `vip`, `friend` and `admin`
  groups first, then run the list; it grants lobby/farm access, explicitly
  denies `multiverse.access.world` for all four roles and `default`, grants
  `towny.wild.*` per world, the one-way mailbox permissions and denies grave
  teleport. Assign each whitelisted player exactly one role group, never leave
  them in `default`, and never grant `multiverse.access.world` or
  `multiverse.access.*` to a player.
- `bootstrap/farm-spawn.txt` — run as an in-game admin player (not the console)
  standing at `farm_s1` spawn: creates the NPC-mayor town `spawn_ferme`, claims
  the spawn buffer and locks its plot flags. Verify with `/plot perm` and
  `/town spawn_ferme`.

Every new season world (`farm_sN`, `farm_sN_nether`, `farm_sN_the_end`) needs
the same create/link/border/WorldGuard/Towny-world lines with its new name.

## Beta whitelist and online mode

The beta is whitelist-only: `ENABLE_WHITELIST: "TRUE"` and `ENFORCE_WHITELIST:
"TRUE"` are the itzg image's server-property mappings (`white-list=true` and
`enforce-whitelist=true` in `server.properties`), and `ONLINE_MODE: "TRUE"`
keeps Mojang authentication on. Add players to the whitelist before the beta
opens; no environment value may disable either setting.

## Deviations from the contract, and why

- **The claim is `-data`, not `-config`, and it is `20Gi`.** It holds a Minecraft
  world, not a settings file. `local-path` is hostPath-backed, so the world lives
  on the `streaming` node's `/mnt/ssd0` and follows that node, not the cluster.
- **The pod starts as root and the image demotes itself to uid 1000.** The
  entrypoint rewrites its `minecraft` account, chowns `/data`, then `gosu`s to
  1000, so the game process is not root. It keeps `CHOWN`/`SETUID`/`SETGID` for
  that path; `allowPrivilegeEscalation: false` and the runtime seccomp profile are
  set. Running as 1000 from the start would drop those capabilities, but it
  depends on `HOME` being writable, which the image does not set, and no pod has
  run to prove it. That is a first-start experiment, not a chart default.
- **The world claim is new and empty.** The old claim `minecraft-lh-2` died with
  Longhorn; the world it held was abandoned by decision
  ([longhorn-disposition](../../../../docs/cleanup/longhorn-disposition.md)). A
  first start is a new world, not a recovery.
- **No CPU limit.** The tick loop is the workload; a throttled server is worse than
  a busy one. The CPU request is a full core because that is what the tick thread
  needs.
- **Readiness and liveness share the TCP connect to the game port.** A Minecraft
  server has no separate dependency that can fail while the JVM stays up, and no
  unauthenticated HTTP endpoint. The port opens when the world is loaded. Sharing
  is the honest choice here, not a shortcut.
- **No HorizontalPodAutoscaler.** A world is a single writer; two replicas would be
  two worlds. The old `autoscaling/v2beta1` template was removed with the rest of
  the scaffold.

## Known debt

- The beta gate is still open: `replicaCount: 0` until the verification matrix
  and card #423 pass. The router forwards `25565/TCP` today because card #423's
  closure rule is not applied; only `replicaCount: 0` keeps nothing answering.
  The configured rules below have not run in game yet.
- The `minecraft-server-data` backup row is not in
  `cluster/helm/backup/values.yaml` yet: it is added after first boot when the
  claim binds (Task 7 Step 5), with the measured size and actual plugin SQLite
  paths. Adding it while the claim is `Pending` breaks `prepare.py` and the
  nightly `nodes-streaming` job.
- **Known fact — ConfigMap size (measured 2026-12-16):** the rendered
  `minecraft-server-config` ConfigMap holds 385 keys and 185,736 bytes of
  key+value data (204,065 bytes as rendered YAML; max key length 96). That is
  well under Kubernetes' 1 MiB ConfigMap limit, and
  `hack/tests/test_minecraft_chart.py` enforces a 700,000-byte ceiling; split
  the tree before it crosses that ceiling.
- Paper's log level has no environment variable: it lives in
  `/data/config/log4j2.xml`, which the image generates on first start and the chart
  does not own. Until a ConfigMap or an init step owns that file, Paper logs at
  `info` and Loki receives it unfiltered. Recorded here rather than hidden.
- The heap (`MAX_MEMORY: 6G`), the memory reservation and the Meowice JVM flags are
  **unmeasured**. The server has not run since the Longhorn failure.
- The fourteen plugin URLs are pinned by hand. Renovate does not follow them.
- The managed config files under `config/` are complete, but SpawnProtection
  1.5 hardcodes some English player strings and GravesX has no keep-equipment
  on respawn; both gaps are recorded above and for the Task 7 beta check.
- `mc-monitor` polls the server over the pod loopback; the exporter is scraped on
  port 8080 by the annotation-based `kubernetes-pods` job. It does not watch
  multiple servers, and it has no per-player detail beyond what the server list
  ping returns.

## Beta operator checklist (pending)

The live beta boot and verification matrix have **not run yet**: every agent
shell is read-only, the branch is not merged, and the live Application still
runs the `develop` chart (no `minecraft-server-config` ConfigMap, no pod,
`minecraft-server-data` Pending, Deployment at `replicaCount: 0`). The operator
runs this sequence from an admin session:

1. **Start the beta in a temporary branch.** Set `replicaCount: 1` in
   `values.yaml` on a temporary beta branch/PR merged to `develop` (or apply it
   through the operator's approved path). Keep `replicaCount: 0` on the feature
   branch itself. If any step below fails, set it back to `0`.
2. **Watch the first boot on `streaming`.** The `config-copy` init container
   finishes first; the startup probe allows ten minutes; the pinned plugin jars
   download from github.com, download.luckperms.net and cdn.modrinth.com
   (unpinned or missing jar fails first boot on purpose). Expect no
   `CreateContainerConfigError`. The `WaitForFirstConsumer` claim binds on the
   first pod that mounts it on `streaming`; confirm PV/PVC are Bound, no volume
   is `Terminating`, and `/mnt/ssd0` holds the claim directory.
3. **Run the four bootstrap lists in order before any player joins**
   (never auto-executed): `bootstrap/worlds.txt` from the console **before
   adding any account to the whitelist or letting anyone join** — it re-asserts
   the managed Multiverse config (`enforce-access true`, `first-spawn-override
   true`, `first-spawn-location community`), locks down the non-playable
   primary world `world`, creates the twelve playable worlds, aliases,
   respawns, links, borders, `keep_inventory` and WorldGuard farm filters.
   Until `community` exists, first spawn cannot resolve and a first join would
   land in `world`. Then run `bootstrap/towny-worlds.txt` on the console, then
   create the `viewer`, `vip`, `friend` and `admin` groups and run
   `bootstrap/luckperms.txt` (assign each whitelisted player exactly one role
   group, never leave them in `default`), then `bootstrap/farm-spawn.txt` as an
   in-game admin at `farm_s1` spawn and read `/plot perm` and
   `/town spawn_ferme` back. Confirm `/mvnp list` shows one linked Nether and
   End per base, `/mv config enforce-access` shows `true`,
   `/mv config first-spawn-location` shows `community`, and only then add
   whitelisted players.
4. **Run the beta matrix with two test accounts** (a friend and a viewer/VIP)
   on a disposable map:
   - whitelist and primary world: an unlisted account is refused at join; a
     new whitelisted account's first join lands in `community` (never `world`);
     `/mvtp world` is refused for viewer, vip, friend and admin; `/mv config
     enforce-access` is `true` and `/mv config first-spawn-location` is
     `community`; `/data/world` is the primary save/datapack host and the
     operator must never grant `multiverse.access.world` or teleport players
     there; a whitelisted viewer/VIP cannot enter `friends` by command, portal
     or respawn, and cannot read its claims; the friend account can enter
     `friends`;
   - lobby: wilderness `towny.wild.*` denied, build only inside a claim, no
     PvP, `keep_inventory` keeps items and XP on death;
   - farm: build/break in wilderness, personal claim, mobs/spawners, owner
     `/plot toggle pvp` gives symmetric PvP only inside the plot, another
     player's chest cannot be opened;
   - Towny: a mayor cannot open or evict a resident plot, voluntary leave
     returns the plot, `/town set mayor` works, forced eviction is admin-only;
   - mailbox (**load-bearing beta gate** — a failure here blocks the gate and
     keeps `replicaCount: 0`; the shared `mailboxgui.player.use` default makes
     these live probes mandatory): farm `/mb send package` to self, lobby
     `/mb open` receives it; **probe 1:** lobby `/mb send package` is refused;
     **probe 2:** farm `/mb open` is refused and physical mailbox registration
     is refused in the farm worlds (`/mb register`, `/mailboxgui:mb register`,
     `/boîteauxlettres inscrire`, `/bala register`), and `/rg flags -w farm_s1
     __global__` lists the active 38-entry `blocked-cmds`; verify no player
     mailbox can be registered or opened in `farm_s1*` and no old lobby stock
     is readable there; a new season world starts with an empty farm inventory
     and no old claims;
   - death: farm death creates an owner-only grave the killer cannot open,
     GravesX stores the whole inventory and half the XP (the approved rule's
     keep-equipment adjustment), lava/void relocation is safe, `/grave tp` is
     denied, SpawnProtection 1.5 is PvP-only for 180 s and ends on attack
     while PvE/TNT/lava still hurts; the `spawn_ferme` claim blocks
     lava/trap placement;
   - revert: a slow unclaim revert removes a test chest, diamond block and
     spawner without dropping loot, and a fast re-claim interrupts it (the
     accepted race); record abandoned-town, `delete_old_residents` and
     succession behaviour, adding an operations step or operator decision if
     stock Towny does not auto-revert an abandoned town;
   - worldgen: `/datapack list` shows `lobby-strip` enabled (the pack is
     copied into `/data/world/datapacks/lobby-strip` on every pod start,
     idempotently); fresh lobby chunks in the Overworld, Nether and End show
     no ores, loot chests, spawners, villages, chest loot or
     villager/zombie-villager curing, while wood/stone/sand remain and hunger
     does not drop — probe fresh chunks in a lobby **Nether and End** for
     absent ores and structures too, because Ore-Control's inner
     `world/minecraft` path semantics for those dimensions are unverified;
     links stay within each base; run one `/mv worldborder` line from
     `worlds.txt` and read it back with `/mv worldborder get`, and confirm the
     `B0` monotonic formula;
   - French: observe join/MOTD, Towny, MailboxGUI, grave/SpawnProtection and
     spawn-sign text with the French client; record every English-only output
     as a gap (SpawnProtection 1.5's hardcoded strings are already known).
5. **Add the backup row after the claim binds and is measured.** Under
   `nodes.streaming` in `cluster/helm/backup/values.yaml`, add
   `- {claim: minecraft-server-data, namespace: minecraft, kind: sqlite, db:
   [<actual plugin SQLite paths under plugins/...>]}` with the measured size
   comment, add `test_backup_matrix_has_minecraft_row` in
   `hack/tests/test_minecraft_chart.py`, run the focused chart/backup tests,
   run `backup-node-streaming` manually (or wait for the nightly job), confirm
   `backup-verify` names it and the `mc-monitor` scrape works. Never add the
   row while the PVC is `Pending`, and never use `kind: files` for live SQLite
   databases unless consistency is documented.
6. **Reset and open the gate.** Reset the disposable beta map, then set the
   final `replicaCount: 1` and open the router port per card #423 only after
   anti-cheat, anti-grief and backup acceptance. The measured fact stays:
   the router forwards `25565/TCP` today (2026-12-10); card #423's rule that
   it stays closed until acceptance is **not applied**, and only
   `replicaCount: 0` keeps nothing answering until the gate passes.

## First start, in order

This is the permanent first start, after the checklist above has passed; the
temporary beta boot in step 1 of the checklist uses the same sequence.

1. Only after the beta verification matrix and the card #423 gate (anti-cheat,
   anti-grief, backup and access work) are accepted.
2. Set `replicaCount: 1` in `values.yaml`.
3. The claim `minecraft-server-data` binds on the first pod that uses it
   (`WaitForFirstConsumer`), so the pod must schedule on `streaming` for the
   claim to exist. There is no old pod to compete with: the previous one has
   been Pending since 2026-08-28.
4. Watch the first boot: the `config-copy` init container must finish before
   the server starts, and the startup probe allows ten minutes. Downloading the
   plugin jars needs egress to github.com, download.luckperms.net and
   cdn.modrinth.com.
5. Run the four `bootstrap/` command lists in the order under
   [Bootstrap commands](#bootstrap-commands-operator-run-never-auto-executed)
   **before adding any player to the whitelist**: worlds and links from the
   console (including the primary world `world` lockdown and first-spawn to
   `community`), then Towny worlds, LuckPerms (explicit `multiverse.access.world`
   deny), and `farm-spawn.txt` as an in-game admin at `farm_s1` spawn.
6. Confirm uid 1000 owns what it writes:
   `kubectl -n minecraft exec deploy/minecraft-server -c minecraft-server -- ls -ln /data`
7. Join from the LAN through the `mc` entryPoint. `OPS` names `vsynthese`; set
   the whitelist only after `bootstrap/worlds.txt` has created `community`, so
   a first join lands in `community` and never in the non-playable primary
   world `world`.
8. **After first boot, when the claim has bound**, add the
   `minecraft-server-data` row under `nodes.streaming` in
   `cluster/helm/backup/values.yaml` with the measured size and actual plugin
   SQLite paths (Task 7 Step 5). Never add it while the claim is `Pending`.
   Confirm the nightly `nodes-streaming` job succeeds with the row in place.
9. The world is new. Do not expect the pre-Longhorn map.

## Verification (no cluster needed)

```bash
helm lint . --namespace minecraft
helm template minecraft-server . --namespace minecraft | kubeconform -strict -summary
./hack/check-exposure.sh --only minecraft
uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_minecraft_chart.py
```

`kubeconform` has no schema for `traefik.io/v1alpha1`, so it reports
`IngressRouteTCP` as an error on every chart in this repo; the other four objects
validate. The exposure checker renders the chart and counts the TCP route, which
is not an HTTP route and carries no middleware.

<!-- chart-contract: readiness exempt — readiness shares the TCP connect to the game port with liveness because no second endpoint reports dependency health -->
