# Minecraft server baseline — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Configure the stopped Paper chart as the approved baseline: safe stripped lobby worlds, seasonal PvP farming world, Towny land rules, one-way resource extraction, owner-only graves, backups and docs, keeping `replicaCount: 0` until the beta gate passes.

**Architecture:** The existing single Paper pod at `cluster/helm/minecraft/minecraft-server` carries the whole stack. Chart-managed plugin/config files and the lobby worldgen datapack are baked into a ConfigMap, copied into `/data` by one init container before the server starts, and the pod is restarted by a config checksum when they change. Multiverse creates per-world maps and Nether/End links; LuckPerms world contexts enforce access and `towny.wild.*`; Towny, SpawnProtection, Prism, a grave plugin, Multiverse-Inventories and MailboxGUI provide the gameplay rules. No Java plugin is written and no economy, war or Velocity layer is added.

**Tech Stack:** Paper `26.2` (`ghcr.io/itzg/minecraft-server`), Helm, Kubernetes ConfigMap/initContainer, Towny, Multiverse (Core/Portals/NetherPortals/Inventories), LuckPerms, Prism, SpawnProtection, MailboxGUI, a maintained grave plugin, a server-side worldgen datapack, backup restic chart and docs checks.

**Spec:** `docs/superpowers/specs/2026-12-16-minecraft-server-baseline-design.md`

## Global Constraints

- No client-side mod required by default; optional client-side mods for ease of use/accessibility are accepted and encouraged while the server stays vanilla-playable; a required client mod/modpack needs an explicit recorded operator waiver; server-side plugins/datapacks remain the default; no Velocity proxy in this plan.
- No economy (`using_economy: false`), no taxes/upkeep, no war (`war_allowed: false`), no SiegeWar/event-war add-on.
- Every image and plugin URL is pinned to an exact release supporting Paper `26.2`; never `latest`.
- `replicaCount` stays `0` until the beta matrix and card #423 gate pass.
- No secret or token is committed; the pod ServiceAccount mounts no token.
- Beta is whitelist-only: the server whitelist is enforced from first start (`ENABLE_WHITELIST: "TRUE"` verified against the itzg image variable); no unlisted account may join; the friends world stays permission-gated for whitelisted viewers/VIPs; public access is a later operator change.
- Player-facing server content is French: plugin locales/messages (`fr-FR` or French where the plugin supports it), server MOTD/name display, world aliases, signs and rules are French; internal world IDs/config keys/docs remain their existing internal names.
- Keep `local-path` claim `minecraft-server-data` on `streaming`, and add `minecraft-server-data` to the backup matrix in the same change.
- A Towny town is a claim on the map; 1 townblock is one 16×16 chunk column. Claim formulas: `R_n = n(n+1)/2`, `C(R) = 8 + 4R + floor(R²/16)`, home reserve convention `4R`, outposts `O_n = 1 + floor((n-1)/2)`.
- Lobby world border base radius `B0=2000`, `Bmax=6000`, `B_target = min(Bmax, ceil(B0 + 64*sqrt(P*) + 16*sqrt(A*)))`, `B_new = max(B_current, B_target, B_manual)`, Nether radius `ceil(B/8)`, End radius `B`.
- Commit emoji prefixes: `🚀` feature, `🐛` fix, `📝` docs, `⬆️` upgrade.

## Review Focus

- A plugin URL that does not support 26.2, or a missing jar, must fail first boot in beta; verify every release before pinning.
- The init container must copy only managed config files and never overwrite world data, plugin databases, or a player's existing private config; verify a second boot keeps the world and databases.
- The worldgen datapack only affects newly generated chunks: every lobby world needs a fresh generation test; an old chunk with ores/villages fails the beta check.
- A wrong permission direction lets a lobby player send mail to the farm or a farm player open old lobby stock; test both directions and self-addressed packages.
- Towny slow revert must not leave valuable blocks or containers outside claims; test `block_ignore`/`block_whitelist` with a chest, diamond block, spawner and rare item, and accept the claim-interrupt race.
- Forced eviction/town deletion must not be available to mayors, and a voluntary leave must return plots without giving the mayor a way to loot resident plots before they leave.

---

### Task 1: Chart config delivery and verified plugin pins

**Files:**
- Modify: `cluster/helm/minecraft/minecraft-server/values.yaml`
- Create: `cluster/helm/minecraft/minecraft-server/templates/configmap.yaml`
- Create: `cluster/helm/minecraft/minecraft-server/config/` (managed config tree; subfolders per plugin/worldgen)
- Create: `cluster/helm/minecraft/minecraft-server/templates/config-copy.sh` (init script; or inline in deployment)
- Modify: `cluster/helm/minecraft/minecraft-server/templates/deployment.yaml`
- Test: `hack/tests/test_minecraft_chart.py`

**Interfaces:**
- `values.yaml` has `image`, `monitor`, `securityContext`, `storage`, `service`, `ingress`, `resources`, `nodeSelector`, `replicaCount`, and `env`; keep these keys intact.
- `env.PLUGINS` is one comma-joined string read by `ghcr.io/itzg/minecraft-server`; every URL is an exact versioned release.
- The ConfigMap is named `{{ include "app.fullname" . }}-config`; init container `config-copy` copies its tree from `/config-template` to `/data`, runs as root only for `cp`/`chown 1000:1000`, and leaves `/data` world/database files untouched.
- Pod annotations include `checksum/config: {{ include (print $.Template.BasePath "/configmap.yaml") . | sha256sum }}`.

- [ ] **Step 1: Write failing chart tests** in `hack/tests/test_minecraft_chart.py`:
  - `test_default_replicas_stay_zero_until_beta_gate`: render chart; assert `Deployment.spec.replicas == 0`.
  - `test_plugins_are_pinned_and_named`: read `env.PLUGINS`; assert no URL contains `latest`; assert the list includes `Multiverse-Core`, `Multiverse-Portals`, `Multiverse-NetherPortals`, `LuckPerms`, `Towny`, `Prism`, `SpawnProtection`, `Multiverse-Inventories`, `MailboxGUI`, the selected grave plugin and the selected villager-block plugin, each with an explicit version; assert no duplicate URL.
  - `test_configmap_contains_managed_files`: render ConfigMap `minecraft-server-config`; assert keys exist for `plugins/Towny/settings/config.yml`, `plugins/Towny/settings/townyperms.yml`, `plugins/SpawnProtection/config.yml`, `plugins/MailboxGUI/config.yml`, `plugins/Multiverse-Inventories/groups.yml`, the grave config, and the datapack root files.
  - `test_init_container_copies_config_and_chowns_only_copied_paths`: assert the deployment has an initContainer named `config-copy`, mounts `minecraft-server-config` at `/config-template` read-only and `/data` at `/data`, and runs a shell command that copies managed paths then chowns only those target paths to `1000:1000` (no recursive `chown -R /data`); assert the server container does not mount the config volume directly over `/data`.
  - `test_checksum_rolls_the_pod`: assert pod template annotation `checksum/config` is a 64-hex sha256.
  - `test_no_serviceaccount_token_or_new_secret`: assert `automountServiceAccountToken: false` and no Secret object is rendered.
  - `test_beta_whitelist_is_enabled`: assert `env.ENABLE_WHITELIST` is `"TRUE"` (or the verified itzg env key that enforces the vanilla whitelist; document if the image uses a different key) and `ONLINE_MODE` stays `"TRUE"`; no `ENABLE_WHITELIST: "FALSE"` or public whitelist-off setting exists in the chart.
- [ ] **Step 2: Run the tests; expect FAIL** (`uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_minecraft_chart.py`).
- [ ] **Step 3: Verify and pin releases for Paper 26.2.** Check each plugin's actual release page for a 26.2/Paper build and record the exact URL in `env.PLUGINS`; for the grave plugin choose the maintained jar that supports 26.2 with owner-only, no killer access, lava/void-safe relocation, configurable expiry, no `/grave tp`, and the keep-equipment/half-XP rule or the closest documented rule; record the chosen jar and any rule adjustment in the chart README. Add `config/` directories and placeholder managed files with the values the later tasks specify.
- [ ] **Step 4: Implement the ConfigMap and copy init container** in `templates/configmap.yaml` and `templates/deployment.yaml`; mount the ConfigMap at `/config-template`, render `.Files.Glob "config/**"` as ConfigMap keys, and make the init command copy only the managed files/directories into `/data` (creating plugin folders as needed) then `chown 1000:1000` those copied paths; use `busybox:1.38.0` or the existing image, pinned, with `allowPrivilegeEscalation: false`, dropped capabilities except `CHOWN`/`FOWNER`/`DAC_OVERRIDE` as required, and seccomp RuntimeDefault; never copy over world/region files or plugin DBs.
- [ ] **Step 5: Run the tests; expect PASS** for Task 1 tests (some later config tests remain to be added in their tasks and will fail until then).
- [ ] **Step 6: Commit** `🚀 feat(minecraft): add managed config and pinned baseline plugins`.

### Task 2: Towny rules, tiers, permissions and access bootstrap

**Files:**
- Create: `cluster/helm/minecraft/minecraft-server/config/plugins/Towny/settings/config.yml`
- Create: `cluster/helm/minecraft/minecraft-server/config/plugins/Towny/settings/townyperms.yml`
- Create: `cluster/helm/minecraft/minecraft-server/bootstrap/towny-worlds.txt`
- Create: `cluster/helm/minecraft/minecraft-server/bootstrap/luckperms.txt`
- Test: `hack/tests/test_minecraft_chart.py`

**Interfaces:**
- Towny world names for beta: `friends`, `community`, `vip`, `farm_s1` (and their `_nether`/`_the_end` pairs); `bootstrap/towny-worlds.txt` lists the exact `/townyworld <world> toggle ...` commands (Towny syntax uses `on`/`off`) for each.
- All player-facing Towny text is French: `config.yml` selects the `fr-FR` language file (and enables it), and any configured messages/aliases are French; the test asserts the selected language is French, not English.
- LuckPerms groups: `viewer`, `vip`, `friend`, `admin`; world contexts are `friends`, `community`, `vip`, `farm_s1`; `towny.wild.*` is granted only in farm worlds.
- `config.yml` uses the actual Towny `0.103.3.1` nesting: `economy.using_economy: false`, `new_world_settings.pvp.war_allowed: "false"`, `claiming.outposts.allow_outposts: true`, `claiming.outposts.limit_outposts_using_town_and_nation_levels: true`, `claiming.distance_rules.min_plot_distance_from_town_plot: 5`, `...min_distance_from_town_homeblock: 5`, `...min_distance_for_outpost_from_plot: 5`, `...max_distance_for_outpost_from_town_plot: 32`, `claiming.overclaiming.being_overclaimed_allows_other_towns_to_steal_land: false`, and `new_world_settings.plot_management.revert_on_unclaim.enabled: true` with slow `speed: 5s` and empty `block_ignore` (or a natural-only `block_whitelist`) so valuable blocks and containers are not exempt.
- Towny levels contain the table values from the spec: Settlement 1/12/1 outpost, Hamlet 3/20/1, Village 6/34/2, Town 10/54/2, City 15/82/3, Metropolis 21/119/3, Megalopolis 28/169/4; caps are `townBlockLimit` and `townOutpostLimit`.

- [ ] **Step 1: Add failing tests** to `test_minecraft_chart.py`:
  - `test_towny_disables_economy_war_and_overclaim`: parse `config/plugins/Towny/settings/config.yml`; assert `economy.using_economy is False`, `new_world_settings.pvp.war_allowed == "false"`, `claiming.overclaiming.being_overclaimed_allows_other_towns_to_steal_land` false; assert the world bootstrap file contains `warallowed off` for every beta world.
  - `test_towny_level_table_matches_formulas`: assert the level list contains thresholds `1, 3, 6, 10, 15, 21, 28`, claim caps `12, 20, 34, 54, 82, 119, 169`, and outpost counts `1, 1, 2, 2, 3, 3, 4`.
  - `test_towny_claim_distance_and_revert_settings`: assert the five distance/outpost keys above, `revert_on_unclaim.enabled` true, `speed` not sub-second/instant, and `block_ignore`/`block_whitelist` do not exempt diamond blocks, chests, spawners or rare blocks (check for absence of those names in an ignore list or presence of natural-only whitelist).
  - `test_mayor_has_no_resident_plot_or_forced_evict_rights`: parse `townyperms.yml`; assert `mayor`/`assistant` groups contain no `towny.claimed.owntown.*`, `towny.command.plot.unclaim`, `towny.command.plot.asmayor`, `towny.command.plot.evict` or `towny.command.town.delete`; assert `towny.claimed.townowned.*` is present for mayors and residents do not get forced management commands.
  - `test_luckperms_denies_wild_building_in_lobby`: read `bootstrap/luckperms.txt`; assert `towny.wild.*` is granted for `farm_s1` contexts and denied/not granted for lobby worlds; no default group receives `multiverse.access.*` (wildcard); explicit `multiverse.access.friends` is given only to `friend`/`admin`.
  - `test_luckperms_mailbox_is_one_way`: assert `mailboxgui.player.packagecommandsend` is allowed in farm context and denied in lobby context, `mailboxgui.player.open` allowed in lobby and denied in farm, and each lobby/farm context has the grant/deny pair.
  - `test_towny_server_text_is_french`: parse `config.yml`; assert the selected/primary language is `fr-FR` (and French is enabled), not `en-US`; if the file contains configured server-facing messages/town or world aliases, assert translations exist in French rather than English.
- [ ] **Step 2: Run tests; expect FAIL.**
- [ ] **Step 3: Write the Towny config/townyperms/bootstrap files** with the exact values above, the war/economy/claim rules, and the permission lockdown; write `bootstrap/towny-worlds.txt` and `bootstrap/luckperms.txt` as console command lists to run once on the beta server (documented in README), not as auto-executed code.
- [ ] **Step 4: Run tests; expect PASS.**
- [ ] **Step 5: Commit** `🚀 feat(minecraft): configure Towny land rules and access bootstrap`.

### Task 3: Worlds, one-way resources, Nether/End links and borders

**Files:**
- Create: `cluster/helm/minecraft/minecraft-server/bootstrap/worlds.txt`
- Create/modify: `cluster/helm/minecraft/minecraft-server/config/plugins/Multiverse-Inventories/groups.yml`
- Create/modify: `cluster/helm/minecraft/minecraft-server/config/plugins/MailboxGUI/config.yml`
- Create: `cluster/helm/minecraft/minecraft-server/config/plugins/Multiverse-NetherPortals/links.yml` (verified 5.1.0 stores links here; `config.yml` holds generated defaults)
- Test: `hack/tests/test_minecraft_chart.py`

**Interfaces:**
- Worlds: `friends`, `community`, `vip` (lobby) and `farm_s1` (farm season); each has `_nether` and `_the_end` worlds created with Multiverse-Core; `worlds.txt` lists the exact `/mv create`/`/mv modify`/`/mvnp link` commands.
- Multiverse-Inventories: lobby worlds share one inventory group; `farm_s1` is its own group for inventory, ender chest and stats.
- MailboxGUI: physical mailboxes in lobby worlds only; `/mb send package` allowed only in farm world; `/mb open` allowed only in lobby worlds; self-addressed packages tested. The MailboxGUI locale/messages are French.
- World display aliases are French (`Amis`, `Communauté`, `VIP`, `Ferme` or equally clear French names; internal IDs stay `friends`/`community`/`vip`/`farm_s1`); server MOTD/name text is French.
- Borders: `worlds.txt` sets the initial border at `B0` and documents the formula/manual update; `B_new` never shrinks; Nether `ceil(B/8)` and End `B`.

- [ ] **Step 1: Add failing tests**:
  - `test_world_bootstrap_names_lobbies_and_farm`: assert `worlds.txt` contains creates for `friends`, `community`, `vip`, `farm_s1` and their nether/end worlds, and `/mv modify <world> set respawn-world <world>` for each overworld plus `respawn-world <farm_s1>` on farm Nether/End; assert no `/mvnp link` connects lobby Nether/End to farm or friends.
  - `test_farm_inventory_group_is_separate`: parse `groups.yml`; assert `farm_s1` is not in the lobby group and lobby worlds are in one group; assert ender chest is not shared across the farm group.
  - `test_mailbox_config_keeps_command_access_and_no_forced_resource_pack`: parse `MailboxGUI/config.yml`; assert command access is enabled, money disabled (no Vault/economy), no forced resource pack, and the selected locale/language is French; the permission split is checked in Task 2's bootstrap test.
  - `test_world_aliases_are_french`: parse `bootstrap/worlds.txt`; assert each lobby/farm world gets a French alias (`Amis`, `Communauté`, `VIP`, `Ferme` or documented French alias) while commands and config keys keep internal world IDs.
  - `test_border_formula_never_shrinks_and_scales_nether`: extract the documented formula from `worlds.txt` or a small Python helper in the test; with `(B_current=2200, B_target=2100, B_manual=0)` expect `2200`; with `P*=15, A*=300` expect radius `ceil(2000+64*sqrt(15)+16*sqrt(300)) = 2525` and Nether radius `ceil(2525/8) = 316`.
- [ ] **Step 2: Run tests; expect FAIL.**
- [ ] **Step 3: Write `bootstrap/worlds.txt`** with the beta commands, `config/plugins/Multiverse-Inventories/groups.yml`, `config/plugins/MailboxGUI/config.yml` and `config/plugins/Multiverse-NetherPortals/links.yml` based on the generated files from a temporary 26.2 install; add the border commands/documentation and verify `/mvnp list` links after bootstrap.
- [ ] **Step 4: Run tests; expect PASS.**
- [ ] **Step 5: Commit** `🚀 feat(minecraft): add lobby and farm worlds, one-way mail and borders`.

### Task 4: Lobby worldgen stripping (per-world structures/ores, global dungeon feature)

**Files:**
- Replace: `cluster/helm/minecraft/minecraft-server/config/datapacks/lobby-strip/` with a small global feature pack disabling only the `monster_room` dungeon feature (pack.mcmeta + minimal JSON + README listing the accepted farm cost and reset requirement)
- Create/modify: Ore Control plugin config under `config/plugins/Ore-Control/...` (from the verified pinned jar; disable ores in lobby worlds only)
- Modify: `values.yaml` (pin Ore Control 26.2-compatible release), `bootstrap/worlds.txt` (add `--no-structures` to all 9 lobby world creates; never farm), `files/config-copy.sh` (copy global feature pack to the primary `/data/world/datapacks/`, not per-lobby-world), and `config/plugins/NoCure/...` as needed
- Modify: `hack/tests/test_minecraft_chart.py`

**Interfaces:**
- **Structures:** all 9 lobby worlds (`friends`, `community`, `vip` × ``, `_nether`, `_the_end`) are created with Multiverse `--no-structures`; farm worlds (`farm_s1*`) keep structures. This removes villages, trial chambers, mineshafts, strongholds, fortresses, bastions, end cities and all loot-bearing structures in lobby only.
- **Ores:** Ore Control 26.2 release disables all ore generation in every lobby world only; farm worlds keep default ores. Its config is based on the pinned jar's generated schema and tested for lobby-only scope.
- **Dungeons:** one small global 26.2 data pack overrides the `monster_room` configured/placed feature to no-op and is copied to the primary server world `/data/world/datapacks/lobby-strip` before first boot; it applies server-wide (accepted cost: farm loses dungeon spawners/chests; natural villages/mineshafts/fortresses/bastions/trial chambers/ancient cities/end cities remain in farm). Data packs are loaded from the primary save, not per Multiverse world; never copy it to per-lobby-world folders.
- **Villagers:** pinned NoCure 1.2.1 blocks zombie-villager curing globally (recorded limitation); lobby has no villages from `--no-structures`. The data pack does not need to remove zombie-villager spawn if curing is blocked; test NoCure config and lobby structures.
- Any already-generated lobby world must be reset and rescanned; old chunks keep what they generated.

- [ ] **Step 1: Add failing tests**:
  - `test_lobby_worlds_created_without_structures`: parse `bootstrap/worlds.txt`; assert `/mv create <lobby world> ... --no-structures` for all 9 lobby worlds and no `--no-structures` for `farm_s1*`.
  - `test_ore_control_disables_lobby_ores_only`: assert Ore Control is pinned in `env.PLUGINS` to a verified 26.2 release, its config disables every vanilla ore in the 9 lobby worlds, leaves farm worlds at default enabled, and no economy or client asset is involved.
  - `test_global_dungeon_datapack_is_minimal_and_copied_once`: parse `config/datapacks/lobby-strip`; assert valid `pack.mcmeta` 26.2 format and valid JSON that overrides `monster_room` to no-op; assert the init script copies it to `/data/world/datapacks/lobby-strip` and not to per-world folders or farm only. The old full biome/structure datapack overrides are removed.
  - `test_no_villager_shortcut_remains`: assert pinned NoCure 1.2.1 config blocks zombie-villager curing and `bootstrap/worlds.txt` removes villages from lobby via `--no-structures`; record the farm curing limitation.
- [ ] **Step 2: Run tests; expect FAIL.**
- [ ] **Step 3: Implement the hybrid stripping.** Pin Ore Control (verified 26.2, exact release URL; inspect its jar for config/commands and world-scoped disable-all-ores setup); add `--no-structures` to the 9 lobby `/mv create` lines; replace the big datapack tree with the minimal `monster_room` no-op pack; update the init copy for `/data/world/datapacks/lobby-strip`; update NoCure docs; keep tests and READMEs honest about the farm dungeon/curing sacrifices.
- [ ] **Step 4: Run tests; expect PASS.**
- [ ] **Step 5: Commit** `🐛 fix(minecraft): strip lobby progression per world without global stripping` (or `🚀` feature commit; update README/report).

### Task 5: Death, grave, spawn protection and claim safety

**Files:**
- Create: `cluster/helm/minecraft/minecraft-server/config/plugins/SpawnProtection/config.yml`
- Create/modify: `cluster/helm/minecraft/minecraft-server/config/plugins/<grave-plugin>/config.yml`
- Create: `cluster/helm/minecraft/minecraft-server/bootstrap/farm-spawn.txt` (admin spawn claim + spawn protection checks)
- Modify: `cluster/helm/minecraft/minecraft-server/config/plugins/Towny/settings/config.yml` if needed for farm plot mob/explosion flags
- Test: `hack/tests/test_minecraft_chart.py`

**Interfaces:**
- SpawnProtection: PvP-only, `protection.default-seconds` 120–180, `restart-when-dying: true`, `mob-protection.on-death: false`, tab-list/proximity warning on, no escalation; no PvPManager installed.
- Farm grave: owner-only, no killer access, no expiry (or maximum supported), lava/void relocation, no `/grave tp`, respawn retains armour/weapons/tools, half XP lost; no `keepInventory` in farm worlds.
- Lobby worlds keep `keep_inventory` true and grave disabled/skipped; farm spawn is an admin-owned Towny claim with outsiders denied build/destroy/use.
- Towny farm plot defaults: owner-only build/destroy/use, mobs allowed in plots, PvP off until owner toggles `/plot toggle pvp`, fire/explosion off unless owner enables.

- [ ] **Step 1: Add failing tests**:
  - `test_spawn_protection_is_fixed_pvp_only`: parse SpawnProtection config; assert `default-seconds` in `[120,180]`, `restart-when-dying` true, `mob-protection.on-death` false, and no escalation/kill-count option in the file; assert no `PvPManager` jar in `env.PLUGINS`.
  - `test_grave_config_is_owner_private_and_no_teleport`: parse the chosen grave config; assert owner-only/private access (or documented equivalent key), no `/grave tp` command enabled, no expiry or configured long expiry, lava/void safety enabled, and no killer loot/access.
  - `test_lobby_keeps_inventory_and_farm_does_not`: assert the world bootstrap/settings have `keep_inventory true` on lobby worlds and `keep_inventory false` on `farm_s1`; assert Towny farm plot PvP default is off with owner toggle permission granted only in farm context.
  - `test_farm_spawn_is_admin_claim`: assert `farm-spawn.txt` creates/claims the spawn town under the admin town owner and locks outsider build/destroy/use; assert SpawnProtection is active only for farm worlds if the plugin has world filtering, otherwise document the validation.
  - `test_death_messages_and_config_text_are_french`: assert configured player-facing messages in SpawnProtection/GravesX/NoCure (where the plugin supports custom messages or locales) are French or use a French locale; if a plugin hardcodes English-only text, record the gap in the chart README and Task 7 rather than ignoring it.
- [ ] **Step 2: Run tests; expect FAIL.**
- [ ] **Step 3: Write the configs and bootstrap commands**; verify the grave plugin's exact keys and adjust to the closest maintained behaviour if keep-equipment + half-XP is not all supported, recording the adjustment in the chart README and spec follow-up. Configure farm spawn protection and plot defaults; do not add any custom plugin.
- [ ] **Step 4: Run tests; expect PASS.**
- [ ] **Step 5: Commit** `🚀 feat(minecraft): add farm death, graves and spawn protection`.

### Task 6: Backups, docs and checks

**Files:**
- Create: `docs/how-it-works/minecraft.md` (banner, one-line summary, how worlds/Towny/death/one-way/borders/backups work, beta/reset caveat)
- Modify: `mkdocs.yml` (nav entry under How it works or Media; keep docs rule)
- Modify: `docs/how-it-works/applications.md` only via `hack/gen_docs.py` if it is generated; do not hand-edit generated output
- Modify: `cluster/helm/minecraft/minecraft-server/README.md` (plugin stack, init config tree, bootstrap commands, beta-first-start order, known verification items)
- Test: `hack/tests/test_minecraft_chart.py`

**Interfaces:**
- **Backup row timing ruling:** the claim `minecraft-server-data` is `Pending` while `replicaCount: 0` and no claim directory exists under `/mnt/ssd0`, so adding the row in Task 6 would fail `prepare.py` (`no directory matching *_minecraft_minecraft-server-data`) and break the nightly `nodes-streaming` job. Add the `minecraft-server-data` row in **Task 7 Step 5 after first boot**, when the claim binds and the measured size and actual plugin SQLite paths exist; keep Task 6 docs/README noting this order.
- Docs page includes the approved rules: no economy/war, solo towns by default, claim/outpost formula, slow revert and accepted claim race, no permanent ruins, lobby wilderness unbuildable, farm grave/corpse run, one-way mailbox, border formula, French player-facing server text, client-mod policy (vanilla-playable by default; optional client-side mods for ease of use/accessibility accepted and encouraged; any required client mod/modpack only under an explicit recorded operator waiver), reset procedure and the fact that `replicaCount` is still 0 until verification.

- [ ] **Step 1: Add failing doc checks** to `test_minecraft_chart.py`: assert `docs/how-it-works/minecraft.md` exists and `mkdocs.yml` names it; assert the chart README states `replicaCount: 0` until the beta gate and no `latest`; assert README notes the backup row is added after first boot when the claim binds. (Do not add the backup-row presence test yet.)
- [ ] **Step 2: Run tests; expect FAIL.**
- [ ] **Step 3: Add the docs/README**; run `hack/check-docs.sh --base origin/develop` and fix links/nav/banner/staleness.
- [ ] **Step 4: Run the full chart suite** (`hack/check-charts.sh --only minecraft`, `hack/check-charts.sh --only backup`, `hack/check-pod-labels.sh`, and `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests`); expect exit 0.
- [ ] **Step 5: Commit** `📝 docs(minecraft): add baseline page and chart notes`.

### Task 7: Beta boot, verification matrix and gate

**Files:**
- Modify: `cluster/helm/backup/values.yaml` (add the `minecraft-server-data` row after first boot when the claim binds and the measured size/DB paths exist) and `hack/tests/test_minecraft_chart.py` (`test_backup_matrix_has_minecraft_row`)
- Modify: `cluster/helm/minecraft/minecraft-server/README.md` (beta checklist and measured facts)
- No other source files except fixes for failed checks.

**Interfaces:**
- Backup row after claim binds: `- {claim: minecraft-server-data, namespace: minecraft, kind: sqlite, db: [<actual plugin SQLite paths under plugins/...>]}` with measured size comment; verify `prepare.py` accepts the row only now that `/mnt/ssd0` holds the claim directory. Never `kind: files` for live SQLite databases unless consistency is documented; never add the row while PVC is Pending.
- The beta runs against the live cluster only after the previous tasks render and lint; use two test Minecraft accounts (a friend and a viewer/VIP) and a disposable beta map; the final map is reset after verification.
- First start order: set `replicaCount: 1` only in a temporary beta branch after tasks 1–6 pass, confirm claim binds on `streaming`, run bootstrap commands, then verify; return to `0` if any gate fails. Card #423 keeps router `25565` closed until anti-cheat, anti-grief and backup acceptance.

- [ ] **Step 1: Run the local gate on the rebased tree**: `git fetch origin && git rebase origin/develop`, `hack/check-charts.sh --only minecraft`, `hack/check-charts.sh --only backup`, `hack/check-docs.sh --base origin/develop`, `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests`; fix failures before the boot.
- [ ] **Step 2: Boot the beta world with `replicaCount: 1`** in the worktree and watch the first boot (startup probe up to ten minutes; plugin jars download from pinned URLs; no create-container-config errors; claim `minecraft-server-data` binds on `streaming`).
- [ ] **Step 3: Run the isolation and permission matrix with the two test accounts**:
  - whitelist enforcement: an unlisted account is refused at join; a manually whitelisted viewer/VIP can join the lobby but cannot enter `friends`;
  - friend account can enter `friends` via portal/command/respawn; viewer/VIP cannot enter `friends` by any route or Nether portal, and cannot read its claims;
  - lobby player cannot break/build in wilderness (`towny.wild.*` denied), can build only inside a claim, cannot PvP in lobby, keeps inventory on lobby death;
  - farm player can build/break in wilderness, can create a personal claim, mobs/spawners spawn there, owner toggles `/plot toggle pvp` and symmetric PvP works only inside, no player can open another's chest;
  - mayor cannot open/evict a resident plot; voluntary leave returns the plot and `/town set mayor` works; forced eviction is admin-only.
- [ ] **Step 4: Run the resource and death matrix**:
  - farm mailbox sends a self-addressed package, lobby opens it, lobby send is refused and farm open is refused; new season world/group starts with empty farm inventory and no old claims (reset procedure);
  - farm death creates an owner-only grave, killer cannot open it, respawn keeps armour/weapons/tools and loses half XP, lava/void death relocates safely, no `/grave tp`; SpawnProtection blocks PvP only, ends on attacking, PvE/TNT/lava still hurts, fixed duration restarts on death;
  - admin spawn claim blocks lava/trap placement near farm spawn;
  - slow unclaim revert removes a test chest/diamond block/spawner without dropping loot; a fast re-claim stops it as accepted; an abandoned plot/town cleanup and `delete_old_residents`/succession behaviour is recorded (if stock does not auto-revert an abandoned town, record the exact gap and add an operations step or operator decision before calling the gate passed);
  - lobby worldgen fresh chunks show no ores, loot chests, spawners, villages, chest loot or villagers/zombie-villager curing; wood/stone/sand remain; no hunger loss; Nether/End links only within each world; friends/VIP isolation and one-way mailbox; run one `/mv worldborder` line from `worlds.txt` and read the border back (`/mv worldborder get`) to confirm the command name/arguments are accepted, and confirm borders at `B0` and monotonic formula manually.
  - physical mailbox access in a farm world is refused/absent (no access point registration or open in farm), so a farm player cannot pull lobby-sent stock via a physical mailbox; try `/mb register`, `/mailboxgui:mb register`, `/boîteauxlettres inscrire` and `/bala register` in farm and expect denial, `/rg flags -w farm_s1 __global__` lists the 38-entry `blocked-cmds`, farm `/mb send package` still works and lobby `/mb open` works; mailboxes work in lobby worlds.
  - player-facing in-game text observed in French with the French client (join/MOTD, Towny messages and plot feedback, MailboxGUI, death/grave/SpawnProtection messages, spawn signs); any English-only plugin output is recorded as a gap and translated via config/plugin locale if supported.
- [ ] **Step 5: Verify backups and observability**: after the claim binds and is measured, add the `minecraft-server-data` row to `cluster/helm/backup/values.yaml` with actual SQLite paths and size comment, add `test_backup_matrix_has_minecraft_row` and run the focused chart/backup tests; run `backup-node-streaming` manually (or wait for the nightly job) and confirm the claim row resolves and `backup-verify` names it; `mc-monitor` scrape works. Confirm `PV`/`PVC` on `streaming`, no `Terminating` volume. Commit this with Step 7.
- [ ] **Step 6: Run the final local gate again**, reset the beta map if the final world is still disposable, set `replicaCount` per the agreed gate (leave `0` until the operator accepts the beta; only then `1` and open the router port per card #423), push, open the PR against `develop`, and hand over with the verification lines.
- [ ] **Step 7: Commit** `📝 docs(minecraft): record beta verification, gate results and backup row`.

### Task 8: Agent RCON access, generated map and in-game guide

**Files:**
- Modify: `cluster/helm/minecraft/minecraft-server/values.yaml`, `templates/deployment.yaml`, `files/config-copy.sh`
- Create: `templates/service-rcon.yaml`, `automation/map.yml`, `automation/guide.yml`, `automation/templates/`
- Create: `hack/minecraft_rcon.py`, `hack/minecraft_ops.py`, `hack/minecraft_automation.py`, `hack/tests/test_minecraft_automation.py`
- Update: `README.md`, `docs/how-it-works/minecraft.md`, `docs/secrets.md`

- [ ] **Step 1: Add failing chart and automation tests** for RCON env Secret ref and LAN-only NodePort, generated file drift, season bump, guide trigger/menu, sign rendering, RCON packet protocol, CLI env/password handling and bootstrap group order.
- [ ] **Step 2: Generate from one map/guide source.** `automation/map.yml` drives worlds/Towny/LuckPerms/farm-spawn, Multiverse groups/links, MailboxGUI, GravesX, Strings channels and Ore-Control; `automation/guide.yml` drives the `guide` datapack and sign command list. `render` writes and `check` verifies all outputs.
- [ ] **Step 3: Add the LAN-only RCON path.** Separate NodePort Service, Secret `minecraft-rcon` mapped only via `secretKeyRef`, no literal password, no Traefik route/router forward; `config-copy` copies all managed datapacks.
- [ ] **Step 4: Add the agent CLI and operator docs.** `rcon` sends one command; `bootstrap [--dry-run]` sends worlds, Towny, group creates and LuckPerms in order; `farm-spawn.txt` and `docs-signs.txt` remain explicit player-run lists; Secret creation, rotation and no-forward rule documented in chart README, docs page and `docs/secrets.md`.
- [ ] **Step 5: Verify** through the focused tests, full suite, chart/docs checks and `helm template` ConfigMap measurement, then commit.

### Task 9: Merge the playful-wolf party and text chat decisions

**Files:**
- Modify: `cluster/helm/minecraft/minecraft-server/values.yaml` (four pinned plugin URLs)
- Create: `config/plugins/DonutTeams/{config,messages,menus}.yml`, `config/plugins/Strings/{config,messages,channels,moderation,death-messages,broadcasts}.yml`, `config/plugins/Strings/emojis/emoji-config.yml`, `config/plugins/Towny/settings/{Channels,ChatConfig}.yml`
- Modify: `hack/minecraft_automation.py` (generated Strings world channels and TownyChat permissions), `automation/guide.yml` (channel commands), `hack/tests/test_minecraft_chart.py`, `README.md`, `docs/how-it-works/minecraft.md`, spec and plan.

- [ ] **Step 1: Add failing tests** for the pins, stripped Donut Team switches, proximity-default/world channels and moderation, French messages/menus, TownyChat config contract, absence of Simple Voice Chat and no forced resource pack.
- [ ] **Step 2: Pin and manage the four plugins.** Donut Teams 2.0.2, Strings 1.8.0, StringsModeration 1.8.0 and TownyChat 0.122 by exact URL; strip Donut Team to party basics; render Strings channels from `map.yml`; move French configs into the ConfigMap; deny Donut Team homes for regular roles in generated LuckPerms.
- [ ] **Step 3: Add TownyChat configuration only.** `Channels.yml` keeps `/tc`, `/tchat` and `/ac` for Donut Teams and exposes town/nation chat as non-focusable `/vchat` and `/nchat`; `ChatConfig.yml` keeps `modify_chat.enable: false`, French tags/formats and Towny `fr-FR` messages; generated LuckPerms grants town/nation and denies the placeholder `general` permission for every role and `default`; update the guide to `/c` and the new commands.
- [ ] **Step 4: Verify and commit** with the full local suite and docs checks.
