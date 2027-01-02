# minecraft-server

A Paper Minecraft Java server (`ghcr.io/itzg/minecraft-server`) with an
`itzg/mc-monitor` sidecar that serves Prometheus metrics, on a world claim the
chart creates.

The live Application is `cluster/argocd/projects/minecraft/minecraft-server.yaml`.
The contract this chart is held to is [`docs/charts/README.md`](../../../../docs/charts/README.md).

## State: the server is intentionally off

`replicaCount: 0`, and it stays `0` until the beta gate passes: the beta
verification matrix and card #423 must be accepted first. The operator decided
on 2026-12-16 (card #423) that the beta's front door is the direct router
forward `25565/TCP` → `192.168.1.46` (measured 2026-12-10 and again 2026-12-16
through the Livebox `Firewall/getPortForwarding` table, which holds no `30575` or
`25575` forward and no DMZ host): whitelisted friends and VIPs only, with
`ONLINE_MODE: "TRUE"`, both whitelist settings enforced, query off and no
Velocity proxy or tunnel. With
`replicaCount: 0` nothing answers on the forwarded port; the baseline
plugin/config stack described below is in place, but none of it has run on the
cluster yet. Set `replicaCount: 1` only after the gate, not before. The
front-door controls, the firewall boundary and the outside verification
procedure are in
[the exposure runbook](../../../../docs/runbooks/minecraft-exposure.md).

While it is off, ArgoCD reports the Application as **Progressing**, not
`Healthy`: the claim is `WaitForFirstConsumer`, so `minecraft-server-data` stays
`Pending` until a pod uses it. That is the expected state of this chart, not
drift — the Application is `Synced` against `develop`, and the Deployment is at
0/0.

The claim is in the backup matrix: the `minecraft-server-data` row was added
under `nodes.streaming` in `cluster/helm/backup/values.yaml` **after first boot**,
once the claim binds and the measured 460.1 MB size and five actual plugin
SQLite paths exist (Task 7 Step 5, card `/tasks/422`). Adding it while
the claim was `Pending` would have made
`cluster/helm/backup/files/prepare.py` fail with
`no directory matching *_minecraft_minecraft-server-data` and break the nightly
`nodes-streaming` job.
[`docs/how-it-works/backups.md`](../../../../docs/how-it-works/backups.md)
carries the matrix and the restore drill is in
[`docs/runbooks/restore.md`](../../../../docs/runbooks/restore.md).

The `IngressRouteTCP` is kept exactly as the live object has it — Traefik's `mc`
entryPoint, `HostSNI(*)`, this chart's Service, and no middleware. The house router
forwards `25565/TCP` to `192.168.1.46` as the chosen direct beta front door
(measured 2026-12-16), so the port answers the internet once a replica runs; with
`replicaCount: 0` nothing answers on it. An HTTP `lan-only` middleware does not
apply to a TCP router, so the route's presence is not a gate: the application is
the gate (`ONLINE_MODE: "TRUE"`, `ENABLE_WHITELIST: "TRUE"`,
`ENFORCE_WHITELIST: "TRUE"`, query off), supported by Paper's `packet-limiter`
(card #418), the `minecraft` NetworkPolicy and the CrowdSec firewall bouncer on
`streaming`, which drops banned addresses on forwarded ports but does not inspect
Minecraft traffic. RCON is a cluster-only ClusterIP Service (`25575`), never a
NodePort (`30575` is gone, card #1701), never forwarded by the router and never
behind Traefik. There is no proxy or tunnel (no Velocity). See
[the exposure runbook](../../../../docs/runbooks/minecraft-exposure.md).

## What it renders

| Object | Name |
|---|---|
| Deployment | `<fullname>` (init `config-copy`, `plugin-bootstrap`, the server, and the `-monitor` sidecar) |
| ConfigMap | `<fullname>-config`, the managed `config/` tree |
| ConfigMap | `<fullname>-plugins`, the pinned plugin URL + SHA-256 manifest |
| Service | `<fullname>`, ClusterIP, port `25565` |
| Service (RCON) | `<fullname>-rcon`, ClusterIP `25575`, cluster-only |
| ServiceAccount | `<fullname>`, token not mounted |
| PersistentVolumeClaim | `<fullname>-data`, `local-path`, `20Gi` |
| IngressRouteTCP | `<fullname>-public`, entryPoint `mc` |

Nothing here is exposed over HTTP through a Service or Ingress. The TickScope
plugin opens a pod-only HTTP metrics listener on `9101`, reachable only by the
Prometheus server pod through the Minecraft NetworkPolicy (see
[Metrics: TPS and MSPT](#metrics-tps-and-mspt-card-1698)).

## Plugin stack, verified for Paper 26.3

Every plugin is pinned to an exact release URL and the SHA-256 of its jar in
the `plugins` list in `values.yaml` (no `latest`, no floating tag) and was
checked against Paper 26.3 on 2026-12-17:

| Plugin | Release | Role | Source (pinned URL) | SHA-256 |
|---|---|---|---|---|
| Multiverse-Core | 5.8.3 | per-world maps and access | [GitHub](https://github.com/Multiverse/Multiverse-Core/releases/download/5.8.3/multiverse-core-5.8.3.jar) | `7d573bcf796960f9d389a5e686a427e59205d199d817c95a80590f144751efa2` |
| Multiverse-Portals | 5.3.0 | portal destinations | [GitHub](https://github.com/Multiverse/Multiverse-Portals/releases/download/5.3.0/multiverse-portals-5.3.0.jar) | `345f0f296bb54e1fd98494260f93fb1ab97ba92f8ad7f6bfba129ea90021ea8d` |
| Multiverse-NetherPortals | 5.1.0 | Nether/End links | [GitHub](https://github.com/Multiverse/Multiverse-NetherPortals/releases/download/5.1.0/multiverse-netherportals-5.1.0.jar) | `a4b3750970b5b710aa942baaff07a8fcef56802cf286b9dcda7e69dd904492cc` |
| Multiverse-Inventories | 5.3.7 | separate lobby/farm inventories | [GitHub](https://github.com/Multiverse/Multiverse-Inventories/releases/download/5.3.7/multiverse-inventories-5.3.7.jar) | `6e0c19a4bca45f8da1a231a3df0b8a9154708ea55d6fc0d8f4a2e3053b4d5a9f` |
| LuckPerms | 5.5.96 | groups and world contexts | [LuckPerms](https://download.luckperms.net/1683/bukkit/loader/LuckPerms-Bukkit-5.5.96.jar) | `7434ccd9e69dd8443f6c8ff1411f54c869058ec6d049cfcec856589c57f6e0cc` |
| Towny | 0.103.3.1 | claims, plots, tiers, slow revert | [GitHub](https://github.com/TownyAdvanced/Towny/releases/download/0.103.3.1/towny-0.103.3.1.jar) | `cf0832394162ff62e1f4d7b1d42950753866cb65e3848d8e1ec98dfc1eedab0c` |
| NBT API | 2.16.2 | Prism 4.5 dependency (Prism refuses to load without it) | [Modrinth](https://cdn.modrinth.com/data/nfGCP9fk/versions/YbFHnngu/item-nbt-api-plugin-2.16.2.jar) | `5808e514107bc6c0b62a71f1bfa0a605e5467c7983c70bae2f41ff31b17e4ef4` |
| Prism | 4.5 (paper) | block/container logging and rollback | [GitHub](https://github.com/prism/prism/releases/download/v4.5/prism-paper-v4.5.jar) | `d0d205ba092e7af10fbf3957dd7df71c28e496d2fe75082da7e4197045f2aa43` |
| SpawnProtection | 1.5 | PvP-only respawn protection | [Modrinth](https://cdn.modrinth.com/data/dl7Te7dw/versions/20GgUcNT/SpawnProtection.jar) | `bd554d86169c336ee87ec27684b3a9e18ac9ebd66747230402b2acc6ae46106d` |
| MailboxGUI | 6.1.0 | one-way farm→lobby packages | [Modrinth](https://cdn.modrinth.com/data/34j7WS4b/versions/S1jlWfPu/MailboxGUI-6.1.0.jar) | `8f138f2047e5e14b93dc259db4d018ac44a0cf04b53353eb2e89d984b2833007` |
| GravesX | 2026.4.9.3 | owner-only farm graves | [Modrinth](https://cdn.modrinth.com/data/vCFaodCy/versions/4n77mgrV/GravesX-2026.4.9.3.jar) | `c88c52ea8ce83e57c26db6d65244b6f16e26e76b0f86c533440c638dab5e6c2c` |
| NoCure | 1.2.1 | blocks zombie-villager curing in the lobby | [Modrinth](https://cdn.modrinth.com/data/t8uQzGuv/versions/XXQYfh32/NoCure-1.2.1.jar) | `584054efe0a286d32134da8a3dc87a7838d87dc219f6afa23ebb125b8a1802b5` |
| WorldEdit | 7.4.6 | WorldGuard dependency | [Modrinth](https://cdn.modrinth.com/data/1u6JkXh5/versions/YFnqiUlL/worldedit-bukkit-7.4.6.jar) | `e0ce67d870ad1fef8a40dd9d7926360caf3bb44722438545d6b20b55f82a0c91` |
| WorldGuard | 7.0.19 | spawn protection regions and farm `blocked-cmds` filter | [Modrinth](https://cdn.modrinth.com/data/DKY9btbd/versions/TtfwTyi6/worldguard-bukkit-7.0.19.jar) | `396df065f1cf38bab9878a0f53a776d5a085ebbf3c41813938b73f95d4eaca03` |
| HiddenOre | 1.6.3 | removes vanilla ores in newly generated lobby chunks only; reward/vein pipeline disabled | [Hangar](https://hangarcdn.papermc.io/plugins/VolmitSoftware/hiddenore/versions/1.6.3-26.1.2-26.3/PAPER/HiddenOre%20v1.6.3%20%5BCraftBukkit%5D%2026.1.2-26.3.jar) | `9dfa2002ee395953b529a12acc3713f188c1867f965a6d6d5efebc9e227e1ed6` |
| Donut Teams | 2.0.2 | party invitations, team chat (`/tc`), friendly-fire toggle | [Modrinth](https://cdn.modrinth.com/data/W75KfqfW/versions/noH5GMA9/DonutTeams-2.0.2.jar) | `14b455f82cd0e73852de3a33fafb00d6a9dc4e6ad751ecf7d73e0ead86da13be` |
| Strings | 1.8.0 | proximity-default French chat, world channels, whisper, broadcast, ignore | [Modrinth](https://cdn.modrinth.com/data/I0GlpBxu/versions/LnUuAFYe/strings-bukkit-1.8.0.jar) | `253f2895032b3ffdc567944527edb60f8add0e65214662c39b06fe5d727a7c79` |
| StringsModeration | 1.8.0 | chat cooldown, link filter and banned-word filter | [Modrinth](https://cdn.modrinth.com/data/LYIgkhBF/versions/A2HzSnDp/strings-moderation-1.8.0.jar) | `3f730b012dff7706ef06a596697deba7a231e15a8ab326ca5fa64f180615c499` |
| TownyChat | 0.122 | town/nation chat (`/vchat`, `/nchat`) with remapped commands | [GitHub](https://github.com/TownyAdvanced/TownyChat/releases/download/0.122/TownyChat-0.122.jar) | `725669475433d685febb12a5b5c7aa753c79d4f356f6e6d70105d26226836b8e` |
| LibertyBans | 1.1.4 | ban, mute, warn, kick, history and undo with French messages | [Modrinth](https://cdn.modrinth.com/data/PgXAUxLZ/versions/7WLjonzv/LibertyBans_Release-1.1.4.jar) | `57303df011ff49747856af4ed818546f19b5dd84b8c627a6666431d0df962634` |
| GrimAC | 2.3.75-a5e8a5d | simulation anticheat for reach, freecam, movement and combat | [Modrinth](https://cdn.modrinth.com/data/LJNGWSvH/versions/8UNOqvp2/grimac-bukkit-2.3.75-a5e8a5d.jar) | `2b9353dc305b323c72be82288e35f3aed783578f17c560cab42a3a58efa4398e` |
| TickScope | 2.1.1 | TPS/MSPT, players and JVM Prometheus metrics (card #1698) | [GitHub](https://github.com/gzimbric/TickScope/releases/download/v2.1.1/TickScope-2.1.1.jar) | `df388478d1d2e014416735bedc26c11178da94bfb5972883b21bdfb05ee5ce5f` |
| Chunky | 1.5.120 | pre-generates every playable world inside its border (card #417) | [Modrinth](https://cdn.modrinth.com/data/fALzjamp/versions/IGu4woND/Chunky-Paper-1.5.120.jar) | `9a389d6f33b6eb26c69dee6054e45877acca5a49aa26850c67ebdf43113d1b4a` |

**Checksum enforcement at boot (card #1704).** The SHA-256 column is not
documentation only. The same URL and hash pair live in the `plugins` list in
`values.yaml`, rendered into the `<fullname>-plugins` ConfigMap as one
`<sha256> <url>` line per jar, and read by the `plugin-bootstrap` init
container (`files/plugin-bootstrap.sh`, same pinned `busybox:1.38.0`) at
`/plugin-manifest/manifest`. On every pod start it checks each jar already in
`/data/plugins` offline and downloads only a jar that is missing or whose hash
does not match; a downloaded file whose SHA-256 differs from the pinned value
fails the init container and refuses to start the server. Any top-level `.jar`
in `/data/plugins` that is not in the manifest is removed, while plugin data
directories are never touched. The server container no longer receives
`PLUGINS`, so the itzg image cannot download jars around the check. A CI-only
download test was rejected: the Woodpecker pull-request gate never downloads
plugin jars, so a tampered artifact would only be caught if someone ran a
download test locally; the
cost of boot-time verification is one network download on a cold claim or after
a plugin version bump, and none on an ordinary restart. Changing a URL or hash
changes the pod's `checksum/plugins` annotation and rolls the Deployment.
All 23 jars in the table are enforced at boot this way; none is CI-only.

**Party and text chat (merged from the playful-wolf session).** Donut Teams 2.0.2
is stripped to the party basics: `levels.enabled`, `bank.enabled`,
`chest.enabled`, `relations.allies`, `relations.enemies`, `stats.enabled`,
`chat.ally-chat`, `update-check.enabled`, `metrics.enabled` and notifications
are all false; sounds are empty; officer/member roles drop homes, bank, chest
and diplomacy. Homes have no switch in Donut Team, so `HOME`/`SETHOME` are
removed from the roles and LuckPerms denies `donutteams.home` for
`viewer`/`vip`/`friend` (admin keeps it for administration). Leaderboards have
no off switch; no admin board is created. French `messages.yml` and
`menus.yml` are delivered under `config/plugins/DonutTeams/`; disabled feature
messages are empty so no English default is sent. Donut Team registers `/tc`
(team chat), with `/tchat` as its alias, and `/ac`/`/achat` for ally chat;
`chat.ally-chat` is off. Those commands stay Donut Team's.

TownyChat 0.122 supplies town and nation chat through the managed
`config/plugins/Towny/settings/Channels.yml` and `ChatConfig.yml`. Its two
useful channels are non-focusable direct-message commands: `/vchat <message>`
reaches the player's town and `/nchat <message>` their nation, while TownyChat
cancels a message from a player with no town or nation and honours the
`towny.chat.town`/`towny.chat.nation` permissions LuckPerms grants to every
role. It deliberately avoids every command owned by the other chat plugins:
`/tc` is Donut Teams party chat and `/tchat` is its alias for that same command,
`/ac` is Donut Teams ally chat, and `/nc` is left unused. The
only TownyChat channel marked `default` is a placeholder whose
`towny.chat.general` permission is denied for every role and for `default`, so
login never focuses a TownyChat channel. `ChatConfig.yml` sets
`modify_chat.enable: false`, so TownyChat formats only its TOWN and NATION
channels and normal chat falls through to Strings; its channel tags and
formats are French and its player messages use Towny's `fr-FR` keys.
TownyChat's hard-coded `/channel` command overlaps Strings' `/channel`; players
use Strings' `/c` alias for Strings channel management (the in-game guide and
this page use `/c`), and no player needs TownyChat's channel-management command
because `/vchat` and `/nchat` speak directly.

Strings 1.8.0 uses French `config.yml`, `messages.yml`, `channels.yml`,
`moderation.yml`, `death-messages.yml`, `broadcasts.yml` and
`emojis/emoji-config.yml`. Proximity (3D, 100 blocks, same world) is the
default channel (priority 10, all twelve playable worlds). One `monde_<id>`
world channel per world (priority 5, scope exactly that world, so messages stay
in the current world) and `global` (priority 1) remain selectable with
`/c <name>`. Whisper `/msg`, `/r`, `/ignore`, `/broadcast`, mentions,
`/rules` and helpop stay available; custom join/leave text is French, MOTD is
off because the guide datapack welcomes players, and no resource pack or emoji
pack is forced (`resource-pack: false`, `replacement` only for text). Strings
Moderation enables a 3-second cooldown, repetition block, URL block with a
small whitelist and banned-word filtering on proximity/world/global; bypass
permissions are not granted. The plugin template leaves some disabled-feature
strings empty rather than English. Voice proximity (Simple Voice Chat) is
explicitly **not installed**: it requires every player to install a client mod
and a UDP port, so text chat covers voice-free play; voice needs a recorded
operator waiver and its own change.

**No client mod is required.** The server is vanilla-playable; optional
client-side mods for ease of use and accessibility are accepted. A required
client mod/modpack (including Simple Voice Chat) needs an explicit recorded
operator waiver before adoption.

## Metrics: TPS and MSPT (card #1698)

**Source decision (2026-12-17):** TPS and MSPT come from the server-side
**TickScope 2.1.1** plugin, pinned above (GPL-3.0-or-later,
<https://github.com/gzimbric/TickScope>, released 2026-12-11, Paper 26.3
supported). It is the only candidate that publishes the tick loop itself:
`mc_tps` per window and exact tick-duration percentiles plus a cumulative
histogram, with no runtime dependency and no custom Java code. The alternatives
were rejected for the card's scope: Paper's bundled spark has no Prometheus
endpoint (it stays the manual `/spark` profiler, so spark-only would leave card
`/tasks/420` unable to alert on TPS/MSPT); a JMX exporter sidecar covers JVM
memory and GC but not Paper's tick loop; and
`sladkoff/minecraft-prometheus-exporter`'s last release (v3.1.2, 2025-02-13)
predates Paper 26.3. `mc-monitor` stays on `8080` for the server-list health and
response metrics.

The pinned hash is the GitHub release asset fetched on 2026-12-17; like every
server plugin it runs inside the game JVM with the server's privileges (world
claim, `server.properties`), so the boot-time SHA-256 gate is the supply-chain
control.

### Source and release-provenance review (card `/tasks/1719`)

Reviewed against the source at tag `v2.1.1` on 2026-12-17. The tag is annotated
(tag object `873bd93450149c8df458dd7f154422a75e1f5348`) and resolves to commit
`49d51562f1e411f4cb4d5ae847e94a912f0a6675`, cut 2026-12-11 02:11:02 UTC; the
GitHub release was published 35 s later and its `TickScope-2.1.1.jar` digest
(`sha256:df388478…5e5f`) matches both the `.sha256` asset and the chart pin.
The tag commit is an ancestor of `main`; `main` moved later the same day to
`5a6bf7f` ("Harden the release and CI workflows (#19)"), which does not change
the tagged source or the asset. The jar contains only `cc.zimbri.tickscope`
classes plus `config.yml`, `plugin.yml` and embedded Maven metadata, and its
embedded `pom.xml`, `config.yml` and `plugin.yml` match the tag. The release
workflow builds from `refs/tags/<tag>`, refuses a tag whose POM version or
commit does not match, and checks out the tag by full ref. Rebuilding the tag
on 2026-12-17 with Maven 3.9.9 and Temurin JDK 17 (`mvn -B clean verify`, 110
tests passing, umask 022 because the file modes are archived) produced a jar
byte-identical to the published asset (`df388478…5e5f`). The risk accepted:
the project is young and
single-maintainer, but the tagged source is a plain read-only metrics exporter
with no outbound calls, no dependency loading and no process execution, and the
chart runs it behind the pod-only listener, the NetworkPolicy and the boot-time
SHA-256 gate.

**Startup.** `onEnable()` calls `saveDefaultConfig()` (writes the shipped
default `config.yml` only if absent), reads `plugins/TickScope/config.yml`,
registers listeners (`AsyncPlayerPreLoginEvent`, join/quit/kick/command/death
counters, chat counter, chunk load/unload counters, and `ServerTickEndEvent`
for tick durations on Paper), binds a plain `ServerSocket` on the configured
`bind-address:port` (`0.0.0.0:9101` here) and starts one accept thread, four
request workers and one deadline thread. On Paper it schedules one synchronous
snapshot immediately and a repeating snapshot every `collection-interval-ticks`
(100 ticks = 5 s), plus a per-tick world-scan step only when `per-world` or
`entity-types.enabled` is on; this chart turns both off. On Folia it uses the
global-region scheduler and reflection on the Folia/Bukkit scheduling and
region TPS/MSPT APIs. It registers `/tickscope` (alias `/ts`) with
`status`/`reload` subcommands, permission `tickscope.admin` (default `op`).
`reload` re-reads and validates `config.yml`; an invalid file is refused and
the running settings stay active, and an endpoint change rebinds the listener
(rolling back to the previous endpoint if the new bind fails).

**Listener paths.** The HTTP server answers only the configured `path`
(`/metrics` here) on `GET` (200, exposition body) and `HEAD` (200, headers
only). Every other path is `404`; every other method (with the right path) is
`405` with `Allow: GET, HEAD`; a missing or wrong bearer token when tokens are
configured is `401` with `WWW-Authenticate: Bearer` before the path is checked
(no tokens configured here, so the gate is the NetworkPolicy); malformed request
lines are `400`; request lines over 8 KiB are `414` and header blocks over 64
lines are `431`; a render failure is `500`. It sends `Connection: close`, has
no keep-alive, no TLS, no other route or health endpoint, enforces a 3 s read
timeout and a 15 s exchange deadline, caps source addresses at
`max-connections-per-address` (2) and drops connections when the four workers
and eight-slot queue are full. **Outbound calls:** none (the only socket is the
listening `ServerSocket`; imports and bytecode contain no HTTP client, URL
connection or process execution); file reads are `config.yml` only, and
`saveDefaultConfig()` is the only write. Event handlers only increment
counters; collectors read Bukkit/Paper APIs, JVM MXBeans and the open-fd count
through `UnixOperatingSystemMXBean`.

The managed `config/plugins/TickScope/config.yml` sets
`server-id: minecraft-server` (matching the Loki `service_name` label), binds
`0.0.0.0:9101` at `/metrics`, leaves auth empty because no Service or Ingress
exists and the NetworkPolicy admits only the Prometheus server pod, and turns
off the per-world and entity-type scans so the unread per-world and entity-type
families are neither collected nor stored. The
`minecraft-tickscope` job in `cluster/helm/monitoring/prometheus/values.yaml`
scrapes the pod IP on `9101` in namespace `minecraft`; the
`allow-minecraft-server` NetworkPolicy admits only the Prometheus server pod on
that port.

| Metric | Labels | Meaning |
|---|---|---|
| `mc_tps` | `server`, `window` (`1m`, `5m`, `15m`) | Ticks per second as Paper reports them; uncapped, so a catch-up can read slightly above 20. Absent until the first collection; Paper pauses ticking with nobody online. |
| `mc_tick_duration_seconds` | `server`, `statistic` (`avg`, `min`, `max`, `p50`, `p95`, `p99`) | Exact tick duration in seconds over the current window (one 5 s window per sample). |
| `mc_tick_time_seconds_bucket` | `server`, `le` | Cumulative tick histogram (5–2500 ms buckets), for `histogram_quantile` across a Prometheus range and across servers. `_sum`/`_count` accompany it. |
| `mc_tick_samples` | `server` | Populated tick samples in the current window. |
| `mc_players_online`, `mc_players_max` | `server` | Connected players and configured slots. |
| `mc_player_ping_seconds` | `server`, `statistic` (`avg`, `max`) | Mean or worst connected-player ping in seconds. |
| `mc_jvm_memory_used_bytes`, `mc_jvm_memory_max_bytes` | `server`, `area` (`heap`, `nonheap`) | JVM memory in use and ceiling (`max` is `-1` when unbounded). |
| `mc_jvm_gc_collections_total`, `mc_jvm_gc_seconds_total` | `server`, `gc` | GC cycles and seconds by collector. |
| `mc_process_cpu_load_ratio`, `mc_process_cpu_seconds_total` | `server` | Server-process CPU ratio (0–1) and CPU seconds. |
| `mc_collection_last_success_timestamp_seconds` | `server`, `stage` | Collection freshness, with `mc_collection_failures_total` for the freshness alerts. |

`server="minecraft-server"` on every series. The plugin also publishes
`mc_jvm_memory_pool_*`, thread, buffer-pool, event (`mc_events_total{event=...}`),
server-setting and collection-health families; the per-world and entity-type
families are off by configuration.

## Performance baseline and world pre-generation (card #417)

Measured on 2026-12-17 on a scratch replica of this chart in namespace
`minecraft-perf` (same server image `2026.12.0-java25-alpine` running Paper
26.3-277, all 23 pinned plugins, same `1000m` CPU request / `4Gi` memory request
and `8Gi` limit, pinned to `streaming`). Online mode and the whitelist were
turned off only on the scratch replica so ten offline protocol-26.3 bot clients
(`perfbot01`..`perfbot10`) could join; the live beta keeps `ONLINE_MODE=TRUE`
and the whitelist. A bot joins with a bare protocol client, stays in
`community` at a ground position placed by `/spreadplayers 0 0 150 1700 false
@a`, is given resistance/saturation, answers keepalive and GrimAC ping
transactions, and the group is re-spread every 60 s to move chunk loading
around the pre-generated border. The 30-minute soak ran with 10 bots online the
whole time.

### Pre-generation (Chunky 1.5.120)

Every playable world was generated inside its map border with the same
commands, run over RCON on the scratch replica:

```text
chunky world <world>
chunky worldborder
chunky start
```

The border is set by the generated bootstrap (`bootstrap/worlds.txt`): 4000
blocks across (radius 2000) for each overworld and End, 500 blocks across
(radius 250) for each Nether. Total: 508,364 chunks (8 x 63,001 overworld/End
and 4 x 1,089 Nether), 45 min 24 s of cumulative Chunky task time, and
`du -sh /data` = 3.9 GiB after generation (world tree 3.5 GiB, plugins and
libraries the rest; the claim is 20 GiB). The Chunky task log recorded the run
date and each world's wall time and chunk count:

| World | Chunks | Wall time | Size on claim | Seed |
|---|---|---|---|---|
| `friends` | 63,001 | 9:22 | 519 MiB | `-1345000886671408678` |
| `friends_nether` | 1,089 | 0:05 | 14 MiB | `24370248533022238` |
| `friends_the_end` | 63,001 | 3:42 | 293 MiB | `-7785000765193127437` |
| `community` | 63,001 | 9:51 | 556 MiB | `-3348613943545750545` |
| `community_nether` | 1,089 | 0:05 | 15 MiB | `715707727720842981` |
| `community_the_end` | 63,001 | 3:41 | 293 MiB | `-8716550953501395761` |
| `vip` | 63,001 | 9:47 | 567 MiB | `4742307926361887529` |
| `vip_nether` | 1,089 | 0:05 | 14 MiB | `637255164592906049` |
| `vip_the_end` | 63,001 | 3:38 | 293 MiB | `5449667262490094351` |
| `farm_s1` | 63,001 | 4:14 | 619 MiB | `-98811929115250808` |
| `farm_s1_nether` | 1,089 | 0:03 | 15 MiB | `-3269152044002271335` |
| `farm_s1_the_end` | 63,001 | 0:33 | 293 MiB | `-8433437560460343518` |

The non-playable primary `world` (13 MiB) and its `the_nether`/`the_end`
(2.4 / 2.2 MiB) are not pre-generated: they are a datapack host and the
bootstrap denies entry. The first boot on the live beta has to run the same
three commands once per playable world (or the operator can copy the generated
world folders from the scratch claim) before players are whitelisted.

### View, simulation and world settings

`VIEW_DISTANCE: "10"` and the now explicit `SIMULATION_DISTANCE: "10"` stay at
10: the 10-bot baseline held 20.0 TPS with MSPT p95 averaging 4.98 ms (max
8.11 ms) over three minutes, so the card's fallback to 8/8 was not needed.
Each candidate world-default change was measured on its own against the
baseline with the same 10-bot load; each was reverted because it did not reduce
MSPT:

| Setting tested | Value | TPS | MSPT p95 avg / max | MSPT avg | Decision |
|---|---|---|---|---|---|
| Baseline | `max-entity-collisions: 8`, `spawn-limits: -1` (vanilla), item despawn off | 20.00 | 5.04 / 8.11 ms | 3.97 ms | kept |
| `collisions.max-entity-collisions` | 2 | 19.99 | 5.80 / 16.88 ms | 4.45 ms | reverted to 8 |
| `entities.spawning.spawn-limits` | ambient 10, axolotls 3, creature 8, monster 50, underground water 3, water ambient 10, water creature 2 | 20.00 | 7.56 / 37.56 ms | 4.95 ms | reverted to `-1` |
| `entities.spawning.alt-item-despawn-rate` | enabled, cobblestone 300 s | 20.00 | 8.62 / 26.33 ms | 5.84 ms | reverted to disabled |

The short runs started right after a pod roll, so their first samples include
chunk warm-up; none of the three produced a gain over the baseline, and none is
needed at this load. Paper 26.3 build 277's generated `paper-world-defaults.yml`
has no entity-activation-range key; the nearest switch is
`entities.behavior.inactive-mob-goal-selector-throttle-rate` (default
`disabled`), left alone. The pre-generation removed chunk-generation spikes:
walking the 10 bots across the pre-generated border did not move p95 above the
baseline.

### Watchdog and working set

**Watchdog.** `MAX_TICK_TIME` moved from `-1` (disabled) to `60000` ms. The
`-Xlog:gc*` log captured during the load runs recorded 278 G1 pauses: longest
51.6 ms, p99 47.1 ms, average 11.0 ms, no Full GC. 60 s is still well above
any GC pause and any world save, while a hung tick loop now ends instead of
staying unresponsive forever. The flag stays `MAX_TICK_TIME: "60000"` in
`values.yaml`.

**Working set.** During the 10-bot runs the JVM heap used at most 2.2 GiB
against its 6 GiB heap (`MAX_MEMORY: 6G`), non-heap at most about 0.5 GiB,
the container RSS about 3.3 GiB, and the cgroup memory peak 3.45 GiB against
the 8 GiB limit. The 6 GiB heap leaves 2 GiB under the 8 GiB limit for
metaspace, code cache and direct buffers, which measured under 1.1 GiB; the
`4Gi` memory request already covers the measured peak. The heap, limit,
request and Meowice flags are therefore kept as they were, now with measured
evidence rather than "unmeasured" debt. The world claim (`minecraft-server-data`,
20 GiB) is `local-path` on the `streaming` SSD and sat at 3.9 GiB used after
pre-generation; disk I/O was not a bottleneck (`streaming` `/dev/sda1` 3% used,
no disk wait in the server logs).

### 30-minute soak (final values)

| Measurement | 30-minute soak (2026-12-17) |
|---|---|
| Bots / samples | 10 bots online, 360/360 samples |
| TPS 1m min / avg | 20.000 / 20.000 |
| MSPT p95 avg / max | 5.67 ms / 33.90 ms |
| MSPT avg mean / max | 4.13 ms / 16.26 ms |
| Tick-duration p50 / p95 (histogram delta) | 2.96 ms / 8.65 ms |
| Heap used max / non-heap max | 2,000 MiB / 483 MiB |
| Container RSS at end / cgroup memory peak | 3,105 MiB / 3.11 GiB |
| G1 GC during run | 1.08 s young, 0.28 s concurrent, 0 old |
| CPU (pod, kubectl top at end) | 154 m |

Ten concurrent players held 20 TPS for the full 30 minutes with MSPT p95
averaging 5.67 ms (worst single 5 s window 33.90 ms), below the 50 ms target.
The numbers above are the run this page records.

## Anti-cheat, Paper hardening and metadata

**GrimAC 2.3.75-a5e8a5d.** Pinned from its official Modrinth release (built
from `GrimAnticheat/Grim` commit `a5e8a5d`, GPL-3.0, published 2026-12-16;
source and SHA-256 in the table above). It starts from the config the plugin
generates at `/data/plugins/GrimAC/config.yml`: no chart override is managed
because the defaults already alert and log without auto-punishing —
`alerts.print-to-console: true`, and the default `punishments.yml` runs
`[alert]` and `[log]` on a flag (the webhook/proxy actions have no target
configured). The console alerts land in Loki under `{namespace="minecraft"}`;
staff keep `grim.*` at operator level until a moderation card grants a narrower
node. The beta probe joins with a reach/freecam test client and confirms the
flag appears in the console/Loki log (and `/grim history` for the operator);
this is recorded on the beta checklist below.

**Paper anti-xray and packet limiter in the managed ConfigMap.**
`config/config/paper-world-defaults.yml` enables anti-xray `engine-mode: 2`
following Paper's recommended configuration (`engine-mode: 2` example in the
Paper docs): `max-block-height: 64` — because `air` is in `hidden-blocks`,
raising the height above the ground would fill surface air with fake ores, so
ores generated above y=64 (some coal/emerald) stay visible and are recorded as
a limit. `hidden-blocks` holds `air`, every overworld and Nether ore, and the
raw-metal blocks that generate in large veins (`raw_copper_block`,
`raw_gold_block`, `raw_iron_block`); Paper's example puts the block-entity
containers and spawners (chest, trapped chest, ender chest, barrel, spawner,
trial spawner, vault) in `replacement-blocks` because they cannot go in
`hidden-blocks` in mode 2, and replaces each listed block with a random hidden
block. The trade-off is cosmetic: the global list includes Nether ores, so fake
ancient debris/quartz can appear in overworld stone, and `air` can cost client
FPS on weak devices; both are accepted for hiding cave faces. The global
`config/config/paper-global.yml` keeps the `packet-limiter` defaults
(`all-packets`: 500 packets / 7 s → `KICK`; `place_recipe`: 5 / 4 s → `DROP`)
and adds `minecraft:ping_request` and `minecraft:status_request` per-connection
overrides (5 / 7 s → `DROP`) so one connection spamming server-list status or
ping is dropped instead of answered. Paper's limiter is per connection; a flood
across fresh connections is not governed by these overrides (recorded limit).
Both files are Paper 26.3 build 277 (`_version: 31`) defaults with only those
changes and were loaded by a local Paper 26.3 start. `unsupported-settings` was
reviewed and all safe defaults kept: headless pistons, permanent block-break
exploits, piston duplication and unsafe end-portal teleportation are off,
username validation and equipment updates stay on, `dont-sanitize` is empty,
world ticking and end-crystal exploit fix stay at their safe values.

**Metadata surface, hiding and what cannot be hidden.** `ENABLE_QUERY: "FALSE"`
disables the GameSpy4 query listener; `ENABLE_STATUS: "TRUE"` keeps the server
list entry readable for the beta probe; `HIDE_ONLINE_PLAYERS: "TRUE"` removes
the player-sample names from the ping response. LuckPerms denies
`bukkit.command.plugins`, `bukkit.command.version` and `bukkit.command.paper`
to `viewer`, `vip`, `friend`, `moderator` and `default` (the `admin` group
keeps them for maintenance; `OPS` still names only `vsynthese`). What remains
visible by protocol: the server list ping still reports the MOTD, the exact
Paper version/protocol number and online/max player counts, which stock Paper
cannot hide without a proxy or plugin; `/help` and tab completion still expose
command names. `ENFORCE_SECURE_PROFILE: "TRUE"` requires Mojang-signed chat
profiles, matching `ONLINE_MODE: "TRUE"`: legitimate Microsoft accounts sign
chat, the client no longer shows the login popup warning that chat messages can
be edited, and a client without a signed profile is refused. The server also
keeps its own moderation evidence (LibertyBans, Prism, Loki and the Discord
report channel); there is no Paper config switch that blocks the client report
UI — that needs a proxy or plugin and is recorded as a limit. The MOTD is French
text in two lines and carries `https://ashuvidz.com/minecraft/`; vanilla
server-list MOTD supports legacy § formatting only, not a clickable link (that
would need a proxy/plugin).

**RCON exposure check (2026-12-16, re-checked 2026-12-17).** The chart renders
exactly one RCON service, `minecraft-server-rcon`, as `ClusterIP` on port
`25575` (the template hardcodes `ClusterIP`; the LAN NodePort `30575` was
removed by card #1701), and the game Service stays `ClusterIP: 25565`. No
rendered `Ingress`/`IngressRoute`/`IngressRouteTCP` references the RCON service,
and Traefik's live Service ports are only `web/80`, `websecure/443`, `mc/25565`,
`sttcp+studp/22000` and `stdiscovery/21027` — no 30575 or 25575. The Livebox's
`Firewall/getPortForwarding` (queried through `http://192.168.1.1/ws` on
2026-12-16) returned seven forwards: 80, 443, 21027, 22000, 25565 to
`192.168.1.46` and 51821/51822 to the edge Pis; it has no 30575 or 25575
forward, and there is no DMZ host. The namespace NetworkPolicy admits port
25575 only from the backup pod's RCON snapshot guard and carries no LAN
`ipBlock` peer; an administrator reaches RCON through
`kubectl -n minecraft port-forward svc/minecraft-server-rcon 25575:25575` from
an admin kubeconfig. The beta checklist still confirms from outside that no
RCON port answers.

## Moderation, reports and appeals

LibertyBans 1.1.4 (`AGPL-3.0-or-later`, upstream metadata lists Paper 26.2, enabled on our local Paper 26.3 start, French messages bundled in the jar)
is the moderation record and command set. Paper's vanilla `/ban` and `/kick` have no mute, timed
punishment or history, and conflict with the plugin's aliases; `config/commands.yml` maps every
moderation alias to `libertybans` so the server always takes the plugin command. The managed
`config/plugins/LibertyBans/config.yml` selects `lang-file: fr` and `Europe/Paris` dates; the
plugin extracts its French message file and creates its local HyperSQL database under
`/data/plugins/LibertyBans/` on first boot, outside the ConfigMap (the world claim holds it; the
backup row is added after first boot like the other databases). Towny's built-in jail stays a
town-mayor feature and is not the staff punishment path; no separate jail plugin or custom Java is
added.

The staff role is `moderator` in `automation/map.yml`: one role group like the player roles, it
sees every lobby and the farm, never the primary world `world`, and is not op (`OPS` stays
`vsynthese`). LuckPerms grants it `libertybans.commands` plus UUID-targeted ban/mute/warn/kick,
undo, notify and list nodes and `prism.lookup`/`prism.modify`; it has no IP targeting, silent mode,
reload, restart, `viewips`, `libertybans.*` or `prism.admin`. `admin` keeps the full
`libertybans.*` and `prism.*` trees. `viewer`, `vip` and `friend` are explicitly denied
`libertybans.commands`, `prism.lookup` and `prism.modify`.

Reports arrive in game by `/helpop` or in the Discord `#signalements-minecraft` channel; a
moderator preserves screenshots, the Loki server log (`{namespace="minecraft"}`, 30-day retention)
and Prism lookup/rollback evidence in a case thread, applies the least punishment and records the
outcome. A second staff member hears appeals in `#appels-minecraft`; `/history` and the undo
commands record the result. Prism retention is configured to 30 days (card #419), matching Loki
and the appeal window; see [Anti-grief: Prism logging, retention and rollback](#anti-grief-prism-logging-retention-and-rollback).
The procedure, evidence rules, beta probes and the Discord handoff text
are in [`docs/runbooks/minecraft-moderation.md`](../../../../docs/runbooks/minecraft-moderation.md).

## Anti-grief: Prism logging, retention and rollback

Prism 4.5 records block and container changes (`block-break`, `block-place`, `item-insert` and
`item-remove` are enabled in the managed config) across every world. It declares `depend: NBTAPI`
in its own `plugin.yml`; the chart pins NBT API 2.16.2 in the `plugins` manifest, because without that
dependency Prism never enables.

The managed files are `config/plugins/prism/prism.conf` and `storage.conf`. Storage is SQLite,
database `prism`, with Prism's default path `.` meaning the plugin folder, so the live database is
`/data/plugins/prism/prism.db` on the `minecraft-server-data` claim (plus `prism.db-wal` and
`prism.db-shm` while the server runs). Card #422's backup row must therefore name
`/data/plugins/prism/prism.db` as a live `sqlite` database, not a `files` copy.

The rehearsal measurements below were taken on a disposable Paper 26.2 (build 135) copy before the
26.3 upgrade; the beta boot re-checks them on 26.3.

**Retention: 30 days**, matching Loki's 30-day retention (`retention_period: 720h` in
`cluster/helm/monitoring/loki/values.yaml`) and the appeal window. `prism.conf` runs
`prism purge start before:30d --nodefaults` every day at 03:00 server time, replacing Prism's
default six-week purge. In a disposable Paper 26.2 (build 135) copy of this chart on 2026-12-17,
after the rehearsal below, `prism.db` measured **729,088 bytes for 2,997 activities** (~243 bytes
per activity including schema and indices). Ten players averaging 500 logged actions a day for 30
days is 150,000 activities, roughly 36 MiB (low hundreds of MiB with SQLite index overhead), far
inside the 20 GiB claim. A synthetic 35-day-old activity was deleted by `prism purge start
before:30d --nodefaults` while the recent rows stayed.

**Rollback rehearsal (2026-12-17 UTC, disposable Paper 26.2 copy, two accounts).** On a test
platform in `farm_s1`, `TestGriefer` (viewer) placed a diamond block at 23:08:10Z and a chest at
23:08:10.7Z and broke dirt at 23:08:11.1Z; `TestOwner` (friend) placed a gold block and a chest and
broke dirt at 23:08:13Z–23:08:14Z. From `TestMod` (non-op `moderator` role), as a player:

```text
/prism lookup p:TestGriefer since:10m
  → placed Block of Diamond just now / placed Chest x3 just now / broke Dirt x2 just now
/prism preview-rollback p:TestGriefer since:10m      → preview ready in 187 ms
/prism preview-apply                                  → Applied 3 changes. Partially Applied 0.
  Skipped 3. Moved 1 entities. Cleared 3 drops.        (reply in 138 ms)
```

Griefer's diamond block and chest were gone and the dirt was back; TestOwner's gold block, chest
and broken dirt were unchanged, proving per-player attribution and that the ten-minute window
rolled back only the named player's changes. A chest placement is logged as `block-place` with
`chest` as the affected block. The same probe (block place and break by `TestOwner`) was repeated
in all twelve playable worlds (`friends`, `community`, `vip`, `farm_s1` and their `_nether` /
`_the_end` pairs) and Prism recorded each one under its own world name; the lobby wild-build deny
was temporarily lifted in the disposable copy only for that probe.

**Fixes from the rehearsal.** Three defects would have stopped the live beta and were fixed in the
same change: Prism 4.5 requires NBT API 2.16.2, now pinned; Towny 0.103.3.1 treats a config
without `version.version` as 0.97.5.10 and its migration chain ends in a `StackOverflowError` on
Paper 26.2, leaving Towny disabled, so the Towny config pins its version block; and Multiverse-Core
5.8.3 rejects `/mv create <name> end` (the token is `THE_END`), so the four End worlds were never
created by `bootstrap/worlds.txt` until `hack/minecraft_automation.py` emitted `THE_END`.

**In-game protection checks on the same copy.** In `community`, `TestOwner` created `VillageTest`
and placed stone inside its claim; `TestGriefer` (viewer, outsider) was refused Build and Destroy
(`Outsiders aren't allowed to Build.` / `Destroy.`) inside the claim and refused in the wild
(`Not allowed to Build in the wild.` / `Destroy in the wild.`). In `farm_s1`, the admin-run
`bootstrap/farm-spawn.txt` created `spawn_ferme` with NPC mayor `NPC1`; `/plot perm` reported
`PVP: OFF Explosions: OFF Firespread: OFF Mob Spawns: ON` and `Perm: Build=r--- Destroy=r---
Switch=r---`, and `TestGriefer` at spawn was refused Build and Destroy. Prism and Towny therefore
met every check; CoreProtect and GriefPrevention were not added. The live beta boot and its in-game
matrix on `streaming` still run on card #423 after `replicaCount: 1`; these checks stay on the beta
operator checklist.

**Chat-filter limitation.** StringsModeration's cooldown, URL whitelist and banned-word filters
cover only Strings channels; TownyChat's `/vchat` and `/nchat` have only its 3-second spam delay and
no filter hook. The beta probe confirms a LibertyBans mute blocks both chat plugins and records any
bypass.

## Agent command access: Paper RCON

Paper's built-in RCON runs on port `25575` in the separate Service
`<fullname>-rcon`. The Service is **ClusterIP**, cluster-only: it is not a
NodePort, not behind Traefik, and the Livebox must never forward `25575`.
RCON is plaintext and grants full console authority, so the namespace
NetworkPolicy admits only the `backup` nodes-streaming pod to it (card #1700)
and no LAN `ipBlock` peer (card #1701). Administrators reach it through
`kubectl port-forward` from an admin kubeconfig (the read-only agent shells get
`403` on `port-forward`); treat `MINECRAFT_RCON_PASSWORD` like an admin
password.

The chart renders no Secret and no literal password. Before the pod starts,
create the existing Secret `minecraft-rcon` in namespace `minecraft` with key
`password` (a long random value; keep the same value in the operator's secret
store and `~/.config/secrets/homelab.env` as `MINECRAFT_RCON_PASSWORD`):

```bash
kubectl -n minecraft create secret generic minecraft-rcon \
  --from-literal=password="$(openssl rand -hex 32)"
```

A missing Secret or key stops the pod at `CreateContainerConfigError`. The
Deployment maps `ENABLE_RCON=TRUE`, `RCON_PORT=25575`,
`BROADCAST_RCON_TO_OPS=FALSE` and `RCON_PASSWORD` from
`secretKeyRef: {name: minecraft-rcon, key: password}`; it never prints the
value. Rotate by updating the Secret, the secret store and `homelab.env`, then
restarting the pod (the server saves on SIGTERM). In an admin session, forward
the RCON Service and point the helper at localhost (its defaults):

```bash
kubectl -n minecraft port-forward svc/minecraft-server-rcon 25575:25575 &
export MINECRAFT_RCON_PASSWORD=...           # required; never an argument
python3 hack/minecraft_ops.py rcon "list"
python3 hack/minecraft_ops.py rcon "/say Bonjour"
python3 hack/minecraft_ops.py bootstrap --dry-run
python3 hack/minecraft_ops.py bootstrap
```

`MINECRAFT_RCON_HOST` (default `127.0.0.1`) and `MINECRAFT_RCON_PORT` (default
`25575`) override the forward when needed.

`rcon` sends one command (leading slash optional) and prints Paper's reply.
`bootstrap --dry-run` prints the ordered worlds → Towny worlds → LuckPerms
groups → LuckPerms permissions sequence without credentials; `bootstrap` sends
the same sequence with a fresh RCON connection per command (Paper closes the
connection after some commands, notably `/mv create`), retrying a failed command
once and printing which command was retried, and creating the role groups before
their permissions. `spawn` builds the community spawn hub from
`bootstrap/spawn.txt`, the other worlds' return-spawn hubs from
`bootstrap/world-spawns.txt`, and then applies `bootstrap/docs-signs.txt`: it
force-loads the community, Friends, VIP and farm spawn areas, runs the
terrain/portals/return portals/signs/lecterns (every block command is wrapped in
`execute in minecraft:<world>`), saves with `save-all flush`, and removes every
force-load (also when a command fails); `spawn --dry-run` prints that sequence.
Only `bootstrap/farm-spawn.txt` remains player-run because Towny's NPC-mayor
town needs a player sender.

### Backup snapshot guard (card #1700)

The backup chart's `backup-node-streaming` job takes the Minecraft world snapshot
without stopping the server: `backup-node.py` sends `save-off` then
`save-all flush` over RCON, stages the SQLite copies and runs restic while saving
stays off, and always sends `save-on` in a `finally` block even when preparation
or restic fails. The server pod never runs the backup. The job reads
`SNAPSHOT_RCON_PASSWORD` from Secret `backup-minecraft-rcon` in namespace
`backup` (same `password` value as `minecraft-rcon`; Secrets do not cross
namespaces) and reaches the RCON Service directly on port `25575`; the
NetworkPolicy allows only the `nodes-streaming` backup pod to that port, and the
router must never forward `25575`.

A failed `save-off` or flush stops the job before restic reads the claim. If the
pod is killed after `save-off` and before its `finally` block, saving stays off:
with an admin `kubectl -n minecraft port-forward svc/minecraft-server-rcon
25575:25575` running, recover with `python3 hack/minecraft_ops.py rcon "save-on"`
and confirm the reply says saving is enabled. The hook's happy and failure paths are tested offline in
`hack/tests/test_backup_rcon.py`; `python3
cluster/helm/backup/files/rcon_hook.py --dry-run pre` prints the pre-snapshot
commands without connecting.

**Lobby stripping (per-world where possible).** All nine lobby worlds
(`friends`, `community`, `vip` and their `_nether`/`_the_end`) are created with
Multiverse-Core 5.8.3 `--no-structures` in `bootstrap/worlds.txt`; farm worlds
keep structures. HiddenOre 1.6.3 replaces the nineteen vanilla ore blocks (coal,
copper, iron, gold, diamond, redstone, lapis, emerald and their deepslate forms,
nether gold, nether quartz, ancient debris) with stone, deepslate or netherrack
in newly generated chunks of the nine lobby worlds only. The generated
`config/plugins/HiddenOre/hiddenore.toml` leaves the global policy off
(`default = false`) and lists each lobby world key as an exception, so
`farm_s1*` and later farm seasons keep vanilla ores without editing the file;
its mining reward and vein pipeline is inert (only unbreakable bedrock is
managed and its single drop rule has chance 0). HiddenOre was adopted on
2026-12-17 because Ore-Control 2026.08.23 fails to enable on Paper 26.3
(`NoClassDefFoundError` on the removed `FeatureConfiguration` class; upstream
issue #59 is open with no fix). Accepted behaviour change: the eleven non-ore
`minecraft:ore_*` features (andesite, diorite, granite, tuff, dirt, gravel,
clay, magma, soul sand, infested stone, blackstone) generate again in lobby
worlds; only the nineteen ore blocks are removed. One minimal 26.3 data
pack, `config/datapacks/lobby-strip`, is copied to the primary world's
`/data/world/datapacks/lobby-strip` on every pod start (idempotent) by the
`config-copy` init container: Paper loads worldgen datapacks globally from that
save, so it neutralises the `monster_room` dungeon feature everywhere. Accepted
farm cost: `farm_s1*` loses dungeon spawners and chests; it keeps villages,
mineshafts, fortresses, bastions, trial chambers, ancient cities and end cities
as sources. Any lobby world already generated without these settings must be
reset and rescanned. HiddenOre only touches newly generated chunks: the beta
checks fresh chunks in a lobby overworld, Nether and End for absent ore blocks
and in `farm_s1*` for present ones (see the beta checklist).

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
`viewer`, `vip`, `friend`, `moderator`, `admin` and `default`; no role gets
`multiverse.access.*`, and every whitelisted player must be assigned exactly
one role group, never left in the default group. For normal travel, every
playable role holds the base node `multiverse.teleport.self.w` plus the finer
nodes `multiverse.teleport.self.w.community` and
`multiverse.teleport.self.w.farm_s1` (the farm node follows the season).
Multiverse's finer-teleport mode requires both the base node and the target's
finer node, so `/mvtp farm_s1` and `/mvtp community` work while `/mvtp world`
stays refused: no finer node or wildcard for `world` is granted, and
`multiverse.access.world` stays denied. Only `community` and the current farm
get finer nodes; `friends`/`vip` travel is not widened here and no wildcard is
used. `bootstrap/worlds.txt`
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

**Villager block.** NoCure 1.2.1 blocks curing a zombie villager (upstream
metadata lists Paper 26.2; it enabled on our local Paper 26.3 start). Its jar has no world filter and its config only holds
`notifications`, so curing is blocked in every world including `farm_s1`
(recorded limitation: farm villagers must come from generated villages or an
admin). Lobby villages are removed by `--no-structures`; no villager or trading
hall can be obtained in the lobby worlds.

### Death, graves and spawn protection

**Lobby worlds keep inventory.** `bootstrap/worlds.txt` sets the vanilla 26.3
`keep_inventory` gamerule per world through Multiverse-Core 5.8.3
`/mv gamerule set keep_inventory true <lobby>` for all nine lobby worlds and
`false` for the three `farm_s1*` worlds. Verified from decompiled
`GameruleCommand` (`<gamerule> <value> [worlds|*]`, permission
`multiverse.core.gamerule.set`) and the 26.3 gamerule ID `keep_inventory`.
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

**WorldGuard spawn protection (all four overworld hubs).** The chart delivers
`config/plugins/WorldGuard/worlds/<world>/regions.yml` for `community`,
`friends`, `vip` and the current farm base (`farm_s1`, following `season`).
Each world has one cuboid region `spawn` centred on its hub and sized from
`spawn.protection_radius` / `world_spawns.<world>.protection_radius` (29 for
community, 17 for the other hubs), covering the full world height (`-64..320`).
The flags deny `build`, `block-break`, `block-place`, `chest-access`, `pvp`,
`mob-spawning`, `tnt`, `creeper-explosion`, `other-explosion`, `fire-spread`,
`lava-fire`, `pistons`, `enderman-grief`, `wither-damage`, and allow `use` so
players can read lecterns and the guide signs; `invincible: allow` keeps the
hub safe from damage. Owners and members are empty; only WorldGuard bypass
(operators) remains exempt. The farm overworld file also carries its
`__global__` region with the `blocked-cmds` mailbox filter, so overwriting it
from the ConfigMap on pod start keeps both the spawn region and the farm
mailbox restriction. `config-copy` overwrites the region files on every pod
start, so a manual edit inside the pod is ephemeral.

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
and unmanaged files in `/data` survive a restart. kubelet mounts a ConfigMap
through an atomic `..data` directory and exposes every top-level item path as a
symlink through it, including directory symlinks for paths like `plugins/` and
`config/`, so the script uses `find -L`, copies only regular files, and prunes
hidden `..*` entries; a `find -type f` alone copies nothing and keeping the
symlinked directories in the copy list fails on `cp`. A test reproduces that
mount layout. It drops all capabilities
except `CHOWN`, `FOWNER` and `DAC_OVERRIDE`, with `allowPrivilegeEscalation:
false`, `readOnlyRootFilesystem: true` and the runtime seccomp profile. The
server container still mounts only the world claim at `/data`.

The `plugin-bootstrap` init container runs after `config-copy` with the same
pinned busybox image, security context and resources. It mounts the
`<fullname>-plugins` ConfigMap read-only at `/plugin-manifest` and the world
claim at `/data`, checks the pinned jar hashes and installs the verified jars
in `/data/plugins`; a mismatch or download failure exits non-zero so the server
container never starts (see [Plugin stack](#plugin-stack-verified-for-paper-263)).
Its `checksum/plugins` pod annotation rolls the Deployment when a URL or hash
changes.

The files under `config/` carry the managed Multiverse-Core primary-world
config, the managed plugin configs (Towny, Multiverse links/groups, the
Multiverse-Portals portal definitions, the WorldGuard spawn-protection regions,
MailboxGUI, SpawnProtection, GravesX, NoCure, Donut Teams, Strings,
StringsModeration, TownyChat and LibertyBans), the root `config/commands.yml`
alias routing, the managed HiddenOre ore-removal config, the root
`config/log4j2.xml` server log configuration (see
[Server logging](#server-logging-log4j2)), and the two managed datapacks:
`lobby-strip` (no dungeon feature) and `guide` (French `/trigger aide` chat
pages, with `Premiers pas` first in the menu and click-to-fill command lines).
No placeholder config remains. The complete baseline rules are on
[`docs/how-it-works/minecraft.md`](../../../../docs/how-it-works/minecraft.md).

**Generated map and guide source.** `automation/map.yml` is the single source
of truth for the world set, season (`farm_s<season>`), aliases, role access,
borders, the community spawn hub with its portal court, the other playable
worlds' return-spawn hubs and the spawn protection bounds; `automation/guide.yml`
owns the French chat pages, signs and lecterns. One renderer rewrites every
dependent file:

```bash
python3 hack/minecraft_automation.py render
python3 hack/minecraft_automation.py check   # fails if generated files drift
uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests/test_minecraft_automation.py
```

Generated outputs are `bootstrap/worlds.txt`, `towny-worlds.txt`,
`luckperms.txt`, `farm-spawn.txt`, `spawn.txt`, `world-spawns.txt`,
`docs-signs.txt`, `config/plugins/Multiverse-Inventories/groups.yml`,
`Multiverse-NetherPortals/links.yml`,
`Multiverse-Portals/portals.yml`, `WorldGuard/worlds/<world>/regions.yml` for
the four spawn worlds, `MailboxGUI/config.yml`, `GravesX/config/grave.yml`,
`Strings/channels.yml`, `config/plugins/HiddenOre/hiddenore.toml` (the nine
lobby exceptions), and `config/datapacks/guide/`. A new season is a one-line
`season` bump plus `render`: worlds, links, permissions, inventory groups, the
farm portal destination, MailboxGUI whitelist, GravesX world filter, Strings
world channels and the farm spawn town text follow. A season bump moves the
finer travel node and the farm return-spawn world to `farm_s<season>`; the
previous season's node stays in LuckPerms because bootstrap only sets
permissions, and is inert unless its old save is restored. `check` is part of
the test suite.

`bootstrap/spawn.txt` sculpts the `community` origin as an organic coastal
headland instead of a square slab: a solid foundation down to y=58, a flat
stone-brick plaza (radius 7) and portal court at y=71, grass banks and trees
inside, and grass/gravel/sand slopes down to the water on the sea side. The
perimeter follows the `shore_edge_heights` angle table in `automation/map.yml`,
approximating the nearby terrain and sea level (63 on the water side, 71-72
toward the inland banks), and the generator raises lower columns so no two
adjacent sculpted terrain columns differ by more than one block, keeping every
terrace and bank climbable.
It keeps the east Nether portal frame (linked to `community_nether`) and the
horizontal west End portal (linked to `community_the_end`), adds a north
stone-brick court with three 5x5 Multiverse-Portals frames (Amis, VIP, Ferme,
with no wall behind them) and signs, lantern posts, trees, boulders and grass
flowers, and sets the world spawn to `0.5, 72, 0.5` facing south.
`bootstrap/world-spawns.txt` builds the same organized hub on a smaller scale
at the configured spawn of each other playable overworld (`friends` at
`-144, 64, -96`, `vip` at `6, 63, -22`, `farm_s1` at `12, 120, 28`): a plaza,
lanterns, the world's own return portal to `community` (also with no back
wall) and the world spawn.
`config/plugins/Multiverse-Portals/portals.yml` holds the matching portal
regions and destinations (including the farm season destination), and
`config/plugins/WorldGuard/worlds/<world>/regions.yml` protects each of the
four hub columns with `build`, block break/place, chest, PvP, damage, mob
griefing and mob spawning denied while `use` stays allowed for lecterns.
`automation/guide.yml` declares the French signs and two lecterns whose written
book pages are rendered from the same guide pages as `/trigger aide`;
`bootstrap/docs-signs.txt` places all signs and lecterns with `execute in
minecraft:<world>`, using 26.x NBT text components (`{text:'...'}`) rather than
JSON strings. `hack/minecraft_ops.py spawn` force-loads the four hub areas,
applies `spawn.txt`, `world-spawns.txt` then `docs-signs.txt`, saves, and
removes every force-load (also on failure). The checked-in lists are the source
for any rebuild after a world reset. If RCON reports a retried book-page
`data modify ... append`, the retry could duplicate a page; re-run `spawn` to
reset the book with its `setblock` and rebuild it cleanly.

The `config-copy` init container copies every directory under `datapacks/`
(`lobby-strip`, `guide`) into `/data/world/datapacks/<name>` on every pod start
(idempotently), never per world.

The `config-copy` init container is idempotent: it overwrites every managed
file (including `plugins/Multiverse-Core/config.yml` and
`world/datapacks/lobby-strip/*`) on every pod start, and never touches region
files or plugin databases. `/data/world` is the primary save and the global
datapack host, and its game world `world` is non-playable; never grant access
to it or teleport a player there.

## Server logging (log4j2)

The chart owns `config/log4j2.xml`, copied by `config-copy` to
`/data/log4j2.xml` (the itzg image writes and reads the file at the server root,
not under `/data/config/`). The file is a managed copy of the template the
`ghcr.io/itzg/minecraft-server` image generates for Paper 26.3 when
`ENABLE_ROLLING_LOGS=true`, with the console filters added here. Two image
variables interact with it:

- `ENABLE_ROLLING_LOGS: "true"` makes the image start Paper with
  `-Dlog4j.configurationFile=log4j2.xml`.
- `REGENERATE_LOG4J2: "false"` stops the image's start script regenerating
  `/data/log4j2.xml` from its own template on every start. Without it the image
  overwrites the managed file; with it, the init container's copy is the one
  Paper loads.

The local rolling file (`logs/latest.log`, inside the pod) stays at `info` and
keeps everything. The two console appenders — `SysOut`, which is container
stdout and therefore what Loki receives, and `TerminalConsole` — use a
`ThresholdFilter` at `warn`, so WARN/ERROR/FATAL lines always pass, plus a
`RegexFilter` allowlist that keeps these INFO audit lines:

- connections: `joined the game`, `left the game`, `logged in with entity id`,
  `lost connection`;
- player commands: `issued server command:`;
- moderation: ban/unban, kick, mute/unmute, warn, pardon, whitelist/blacklist
  and the French stems (`banni`, `expuls`, `muté`, `averti`, `puni`, `sanction`).

Other INFO lines (startup chatter, chunk saving, ordinary chat) appear only in
the pod-local rolling file, not in container stdout or Loki. To read the log
during the beta boot, query Loki through Grafana's datasource proxy as in
[`docs/observability-conventions.md`](../../../../docs/observability-conventions.md#how-to-query-the-stack):

```bash
curl -sG --cacert ~/.config/secrets/kub-local/local-ca.pem \
  -H "Authorization: Bearer $GRAFANA_TOKEN" \
  "https://grafana.kub.internal/api/datasources/proxy/uid/P8E80F9AEF21F6940/loki/api/v1/query" \
  --data-urlencode 'query={namespace="minecraft"}'
```

On the beta boot, confirm `{namespace="minecraft"} |= "joined the game"` (and
the command/moderation lines from the probe) is present while INFO startup spam
is absent. **Measured 2026-12-17 (first beta boot, 01:50 CET):** the pod did not
use the managed file. `config-copy`'s `find -type f` skipped kubelet's ConfigMap
symlinks, so `/data/log4j2.xml` was absent when the image's start script ran;
the image logged `Generating log4j2.xml from template in /data/log4j2.xml` and
generated the default template at `info` despite `REGENERATE_LOG4J2=false`,
because its condition is `[ ! -e "$LOGFILE" ] || isTrue REGENERATE_LOG4J2`.
Loki `{namespace="minecraft"}` therefore held INFO chatter, including
`[RCON Listener #1/INFO]` lines and `Server thread/INFO` startup and chat lines,
and `/data/log4j2.xml` had no `ThresholdFilter`. The `config-copy` walk now
follows kubelet's symlinked directory and file entries with `find -L` and
prunes hidden `..*` entries; kubelet also symlinks the top-level directories
(`config`, `plugins`, `datapacks`) through `..data`, so the directory walks use
`-L` too. **Measured 2026-12-17 03:25 CET on pod
`minecraft-server-644469d598-wf9jk`:** the image logged `log4j2.xml already
exists and is up to date, skipping generation`, `/data/log4j2.xml` matched the
rendered ConfigMap key (SHA-256
`d913b74761610b2fb9e9e2d21482d7c164dae3f2e9009f850722271adefd857a`) with 2
`ThresholdFilter` entries, container stdout held 15 `/WARN]` lines and zero
`/INFO]` lines, and Loki `{namespace="minecraft"}` from the pod start held 55
lines: 16 `/WARN]`, zero `/INFO]` and zero matches for `punishments`. The RCON
listener and startup INFO lines remain in the pod-local
`/data/logs/latest.log`, absent from stdout and Loki. Moderation tokens are
bounded with non-letter lookarounds so startup chatter like LibertyBans'
`punishments-database` no longer matches; the chart test covers join/leave,
command and English/French moderation forms. Live player audit lines arrive
when a player joins or runs a command during the beta probes; query
`{namespace="minecraft"} |= "joined the game"` or `|= "issued server command:"`
to confirm them. Card `/tasks/1699` carries the verification.

## Bootstrap commands (generated, agent-run over RCON or player-run in game)

The files under `bootstrap/` are generated command lists, never chart init
jobs. Re-render after editing `automation/map.yml` or `automation/guide.yml`.

- `bootstrap/worlds.txt`, `bootstrap/towny-worlds.txt` and
  `bootstrap/luckperms.txt` are RCON-safe: run them in order with
  `python3 hack/minecraft_ops.py bootstrap` after the first start has generated
  the plugin configs, and **before adding any account to the whitelist or
  letting anyone join** (until `community` exists, first spawn cannot resolve
  and a new player would stay in `world`). The helper sends worlds, Towny
  worlds, `lp creategroup` for every role, then the LuckPerms permissions.
  Re-running a create on an existing world reports an error and changes
  nothing; the other lines converge. It re-asserts the managed Multiverse-Core
  config (`enforce-access true`, `first-spawn-override true`,
  `first-spawn-location community`), locks down the non-playable primary world
  `world`, creates the twelve playable worlds (nine lobby worlds with
  `--no-structures`, three farm worlds), the French aliases, respawn worlds,
  Nether/End links, initial borders, the WorldGuard `blocked-cmds` filter on the
  farm worlds and per-world `keep_inventory`; enables Towny/claims and sets PvP
  per world; and applies all role permissions (access, `towny.wild.*`, one-way
  mailbox, plot PvP toggle, Donut Team home denial, TownyChat town/nation
  permissions and placeholder default denial, `multiverse.access.world`
  deny for every role and `default`, explicit `multiverse.portal.access.*`
  per-portal grants/denials for all six portals, and LibertyBans/Prism nodes
  for `moderator` and `admin` with explicit denials for regular roles). Assign each
  whitelisted player exactly one role group (`viewer`, `vip`, `friend`,
  `moderator` or `admin`), never leave them in `default`, and never grant
  `multiverse.access.world` or `multiverse.access.*` to a player.
- `bootstrap/farm-spawn.txt` is **player-run**: an in-game admin stands at
  `farm_s1` spawn and runs it (Towny's NPC-mayor town needs a player sender),
  creating the `spawn_ferme` claim and locking its plot flags. Verify with
  `/plot perm` and `/town spawn_ferme`.
- `bootstrap/spawn.txt`, `bootstrap/world-spawns.txt` and
  `bootstrap/docs-signs.txt` are **agent-run over RCON**: after editing the
  `spawn` or `world_spawns` blocks in `automation/map.yml` or the signs and
  lecterns in `automation/guide.yml`, run `render`, then
  `python3 hack/minecraft_ops.py spawn` (or `spawn --dry-run` to inspect). Each
  block command is wrapped in `execute in minecraft:<world>`, so the helper
  force-loads the community spawn and the Friends, VIP and farm spawn hubs,
  applies the terrain, portals, return portals, signs and lecterns (with a
  written book on each lectern built page by page), saves and releases every
  force-load. The chat guide itself (`/trigger aide` and first-join
  welcome naming `Premiers pas`) is delivered automatically by the `guide`
  datapack in the ConfigMap. The menu opens with
  the `premiers_pas` page (seven first-ten-minutes steps), then `connexion`,
  `regles`, `mondes`, `claims`, `mort`, `ressources` and `commandes`; gameplay
  command lines use `suggest_command` (`/mvtp farm_s1`, `/mvtp community`,
  `/town new`, `/plot claim`, `/mb send package`, `/mb open`, `/helpop`) so a
  click fills chat and the player presses Enter, while menu and return buttons
  run `/trigger aide set <n>`. The `connexion` page carries the player version,
  address (`minecraft.ashuvidz.com`, port `25565`), whitelist request path
  (Discord Ashulab), client-mod rule and help pointer; the player-facing French
  onboarding page is `docs/how-it-works/minecraft-onboarding.md` and the public
  pages are `https://ashuvidz.com/minecraft/premiers-pas/` and
  `https://ashuvidz.com/minecraft/guide/`.

Changing `season` in `automation/map.yml` and running `render` regenerates
every season-dependent file and command list; the `check` test keeps the
checked-in output honest.

## Beta whitelist and online mode

The beta is whitelist-only: `ENABLE_WHITELIST: "TRUE"` and `ENFORCE_WHITELIST:
"TRUE"` are the itzg image's server-property mappings (`white-list=true` and
`enforce-whitelist=true` in `server.properties`), and `ONLINE_MODE: "TRUE"`
keeps Mojang authentication on. Add players to the whitelist before the beta
opens; no environment value may disable either setting.

The access model, the add/remove procedure over RCON, the five role groups
(`viewer`, `vip`, `friend`, `moderator`, `admin`) and the staff rules are in
[the Minecraft access runbook](../../../../docs/runbooks/minecraft-access.md).
The `moderator` staff role and its moderation commands are in
[the moderation runbook](../../../../docs/runbooks/minecraft-moderation.md);
`OPS` stays limited to the named person in `env.OPS` (`vsynthese` today), and
a server operator bypasses the whitelist and holds console authority, so never
grant `OPS` as a shortcut for player access.

## Deviations from the contract, and why

- **The claim is `-data`, not `-config`, and it is `20Gi`.** It holds a Minecraft
  world, not a settings file. `local-path` is hostPath-backed, so the world lives
  on the `streaming` node's `/mnt/ssd0` and follows that node, not the cluster.
- **The pod starts directly as uid 1000, not as root.** The image entrypoint's
  root-then-`gosu` path hung at `setuid` on the cluster kernel with image
  `2026.12.0` (measured 2026-12-17: gosu stayed uid 0 with gid 1000, spinning,
  the server never reached `start-configuration`). The chart sets `runAsUser` and
  `runAsGroup` to 1000 with `allowPrivilegeEscalation: false` and no capabilities;
  the image's start script takes its non-root branch, `HOME` is pinned to `/data`
  and `config-copy` makes the claim root writable (`chmod 0777`, child paths
  chowned to 1000).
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
  and card #423 pass. The router forwards `25565/TCP` as the direct beta front
  door; only `replicaCount: 0` keeps nothing answering, and the outside checks
  (status ping, unlisted refusal, whitelisted join, ping flood) are still
  pending the beta boot. The configured rules below have not run in game yet.
- The `minecraft-server-data` backup row is not in
  `cluster/helm/backup/values.yaml` yet: it is added after first boot when the
  claim binds (Task 7 Step 5), with the measured size and actual plugin SQLite
  paths. Adding it while the claim is `Pending` breaks `prepare.py` and the
  nightly `nodes-streaming` job.
- The RCON snapshot guard (`save-off` / `save-all flush` / `save-on`) is wired
  into `backup-node-streaming` and tested offline, but the beta evidence that
  flush succeeds, saves are back on and the database files are consistent is
  still pending on the running server (card #422).
- **Known fact — ConfigMap size (measured 2026-12-19):** the rendered
  `minecraft-server-config` ConfigMap holds 58 keys and 257,232 bytes of
  key+value data (max key length 83); the `<fullname>-plugins` ConfigMap holds
  one `manifest` key and 3,559 bytes. Both are well under Kubernetes' 1 MiB
  ConfigMap limit, and
  `hack/tests/test_minecraft_chart.py` enforces a 700,000-byte ceiling; split
  the tree before it crosses that ceiling. The Application syncs server-side
  (`ServerSideApply=true`, like Traefik): client-side apply writes the whole
  manifest into the `kubectl.kubernetes.io/last-applied-configuration`
  annotation, which is capped at 262,144 bytes, so a ConfigMap above that size
  fails its first sync with `metadata.annotations: Too long`.
- **Paper config dumps freeze the reviewed defaults.** `paper-global.yml` and
  `paper-world-defaults.yml` are complete Paper 26.3 build 277 files
  (`_version: 31`); a Paper image bump must be re-diffed against the new
  generated defaults before merging, or the old defaults silently persist for
  every key not named here.
- **Anti-xray above y=64 and per-connection ping limits.** Hidden ores above
  y=64 (high coal/emerald) are not obfuscated because `air` in `hidden-blocks`
  would otherwise fill surface air; the pitfall is per connection, so a ping
  flood from many fresh connections waits on a proxy or a `rate-limit`/firewall
  layer.
- The heap (`MAX_MEMORY: 6G`), the memory reservation and the Meowice JVM
  flags are measured for a 10-player load on the scratch replica (see
  [Performance baseline and world pre-generation](#performance-baseline-and-world-pre-generation-card-417));
  a wider player count still needs its own run.
- The twenty-three plugin URLs are pinned by hand for Paper 26.3; Renovate does not follow them. GrimAC's generated config is not managed in the ConfigMap (defaults are used); if a later change needs a GrimAC setting, add a managed `plugins/GrimAC/config.yml` and a chart test rather than editing `/data` by hand.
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

1. **Create the RCON Secret and start the beta in a temporary branch.**
   Create `minecraft-rcon` in namespace `minecraft` with key `password` and
   export `MINECRAFT_RCON_PASSWORD` as described under [Agent command access:
   Paper RCON](#agent-command-access-paper-rcon). Then set `replicaCount: 1` in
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
3. **Apply the generated bootstrap lists in order before any player joins**
   (never auto-executed): run `python3 hack/minecraft_ops.py bootstrap --dry-run`
   to inspect the generated worlds → Towny worlds → LuckPerms groups →
   LuckPerms permissions order, then `python3 hack/minecraft_ops.py bootstrap`
   **before adding any account to the whitelist or letting anyone join** —
   worlds re-asserts the managed Multiverse config (`enforce-access true`,
   `first-spawn-override true`, `first-spawn-location community`), locks down
   the non-playable primary world `world`, creates the twelve playable worlds,
   aliases, respawns, links, borders, `keep_inventory` and WorldGuard farm
   filters. Until `community` exists, first spawn cannot resolve and a first
   join would land in `world`. The helper then creates the `viewer`, `vip`,
   `friend`, `moderator` and `admin` groups and applies `bootstrap/luckperms.txt`
   (assign each whitelisted player exactly one role group, never leave them in
   `default`), then an in-game admin at `farm_s1` spawn runs
   `bootstrap/farm-spawn.txt` and reads `/plot perm` and `/town spawn_ferme`
   back. Then run `python3 hack/minecraft_ops.py spawn` to build the community
   spawn platform, portals, French signs and lectern books; confirm `/mv info
   community` shows spawn `0.5, 72, 0.5` and `/mvnp list` shows one linked
   Nether and End per base, `/mv config enforce-access` shows `true`,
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
   - world travel and guide: a regular role (viewer) runs `/mvtp farm_s1` from
     `community` and `/mvtp community` from the farm, while `/mvtp world` stays
     refused; in the 26.3 client a menu button opens a page and a gameplay
     command line fills the chat without running;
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
     absent ores and structures too, and in `farm_s1*` for present ores, since
     HiddenOre acts per world key on newly generated chunks; the non-ore
     `minecraft:ore_*` blobs (andesite, dirt, gravel, tuff, etc.) are expected
     to generate in lobby worlds;
     links stay within each base; run one `/mv worldborder` line from
     `worlds.txt` and read it back with `/mv worldborder get`, and confirm the
     `B0` monotonic formula;
   - French and chat: observe join/MOTD, Towny, MailboxGUI,
     grave/SpawnProtection, Strings and TownyChat `/vchat`/`/nchat` and
     spawn-sign text with the French client; confirm `/vchat`/`/nchat` stay
     inside the player's town/nation, `/tc` stays Donut Teams party chat and
     `/c` manages Strings channels; record every English-only output as a gap
     (SpawnProtection 1.5's hardcoded strings are already known);
   - moderation: a non-op `moderator` account (not `admin`, never `vsynthese`)
     runs `/mute <test> 5m test`, `/history <test>`, `/unmute <test>`,
     `/ban <test> 5m test`, `/unban <test>` and `/prism lookup p:<test>`,
     `/prism preview-rollback p:<test>` and `/prism preview-apply` on a test
     account; confirm `/data/plugins/prism/prism.db` exists and the 30-day
     purge schedule in `prism.conf` loaded; confirm the muted
     account cannot chat on Strings and `/vchat`/`/nchat`, the banned account
     cannot join, the undo commands restore access and `/history` names the
     moderator as operator; confirm regular roles are refused and no IP/silent
     form works; record the run date and result in
     [`docs/runbooks/minecraft-moderation.md`](../../../../docs/runbooks/minecraft-moderation.md) and
     change its status from pending to proved;
   - exposure: follow
     [`docs/runbooks/minecraft-exposure.md`](../../../../docs/runbooks/minecraft-exposure.md)
     from outside the LAN — a status ping returns version `26.3`, an unlisted
     account is refused, a whitelisted friend/VIP joins and lands in
     `community`, a bounded ping flood stays bounded by Paper's packet-limiter
     without pinning CPU, and no RCON port (`30575` is no longer a NodePort,
     `25575` is ClusterIP-only) is reachable from the internet. Record the
     commands and results on card #423.
   - logging: after a join/leave, a player command and a moderation command,
     query Loki `{namespace="minecraft"}` and confirm the join/leave, command
     and moderation lines plus WARN/ERROR arrived while INFO startup chatter
     did not; confirm `/data/log4j2.xml` matches the rendered ConfigMap key; record
     the query and result on card `/tasks/1699`.
   - anti-cheat and hardening: join with a test client using reach/freecam and
     confirm GrimAC alerts in the console/Loki (`{namespace="minecraft"}`) and
     `/grim history` for the operator, that `/data/plugins/GrimAC/config.yml`
     is the generated defaults, and that Paper accepted the two managed configs
     without a warning; probe fresh chunks with an X-ray client and confirm
     fake ores appear (anti-xray engine mode 2 active), send more than five
     server-list status/ping requests in 7 s **on one connection** and confirm
     the excess is dropped without pinning CPU, confirm a ping response hides
     player sample names and that a query probe on UDP 25565 is refused, and
     confirm `viewer`/`vip`/`friend` accounts are refused `/plugins`,
     `/version` and `/paper`. Confirm RCON over `kubectl port-forward` with an
     admin kubeconfig, and that the ExternalIP/NodePort and Traefik paths
     remain closed.
5. **Create `backup-minecraft-rcon` and add the backup row after the claim binds and is measured.**
   First create the RCON snapshot Secret in the `backup` namespace with the same
   `password` value as `minecraft/minecraft-rcon`:
   `kubectl -n backup create secret generic backup-minecraft-rcon --from-literal=password="$MINECRAFT_RCON_PASSWORD"`.
   Then under `nodes.streaming` in `cluster/helm/backup/values.yaml`, add
   `- {claim: minecraft-server-data, namespace: minecraft, kind: sqlite, db:
   [<actual plugin SQLite paths under plugins/...>]}` with the measured size
   comment, add `test_backup_matrix_has_minecraft_row` in
   `hack/tests/test_minecraft_chart.py`, run the focused chart/backup tests,
   run `backup-node-streaming` manually (or wait for the nightly job), confirm
   `backup-verify` names it, the `mc-monitor` scrape works, the job log shows
   the RCON guard ran (`save-off`, `save-all flush`, `save-on` without an error),
   and `python3 hack/minecraft_ops.py rcon "save-on"` (from an admin session with the RCON
   port-forward running) confirms saving is enabled
   afterwards. Record that beta evidence on card #422. Never add the row while
   the PVC is `Pending`, and never use `kind: files` for live SQLite databases
   unless consistency is documented.
6. **Reset and open the gate.** Reset the disposable beta map, then set the
   final `replicaCount: 1` only after anti-cheat, anti-grief, access, exposure
   and backup acceptance. The router forward stays the direct `25565/TCP` →
   `192.168.1.46` beta door recorded by card #423; no router change is needed,
   and only `replicaCount: 0` keeps nothing answering until the gate passes.

## First start, in order

This is the permanent first start, after the checklist above has passed; the
temporary beta boot in step 1 of the checklist uses the same sequence.

1. Only after the beta verification matrix and the card #423 gate (anti-cheat,
   anti-grief, backup, access and exposure work) are accepted. The router
   already forwards `25565/TCP` as the direct beta door; RCON is cluster-only
   (`ClusterIP` `25575`, no NodePort), so keep 30575/25575 out of every router
   rule and Traefik route.
2. Create the `minecraft-rcon` Secret (key `password`) and set `replicaCount: 1`
   in `values.yaml`.
3. The claim `minecraft-server-data` binds on the first pod that uses it
   (`WaitForFirstConsumer`), so the pod must schedule on `streaming` for the
   claim to exist. There is no old pod to compete with: the previous one has
   been Pending since 2026-08-28.
4. Watch the first boot: the `config-copy` init container must finish before
   the server starts, and the startup probe allows ten minutes. Downloading the
   plugin jars needs egress to github.com, download.luckperms.net and
   cdn.modrinth.com.
5. Run the generated `bootstrap/` command lists in the order under
   [Bootstrap commands](#bootstrap-commands-generated-agent-run-over-rcon-or-player-run-in-game)
   **before adding any player to the whitelist**: `python3 hack/minecraft_ops.py
   bootstrap` for worlds/links, Towny worlds and LuckPerms (including the
   explicit `multiverse.access.world` deny and role groups), then
   `farm-spawn.txt` as an in-game admin at `farm_s1` spawn, and
   `python3 hack/minecraft_ops.py spawn` for the community spawn, the Friends /
   VIP / farm return-spawn hubs, signs, lecterns and portals.
6. Confirm uid 1000 owns what it writes:
   `kubectl -n minecraft exec deploy/minecraft-server -c minecraft-server -- ls -ln /data`
7. Join from the LAN through the `mc` entryPoint. `OPS` names `vsynthese`; set
   the whitelist only after `bootstrap/worlds.txt` has created `community`, so
   a first join lands in `community` and never in the non-playable primary
   world `world`.
8. **After first boot, when the claim has bound**, create
   `backup-minecraft-rcon` in namespace `backup` with the same password as
   `minecraft-rcon`, then add the `minecraft-server-data` row under
   `nodes.streaming` in `cluster/helm/backup/values.yaml` with the measured size
   and actual plugin SQLite paths (Task 7 Step 5). Never add it while the claim
   is `Pending`. Confirm the nightly `nodes-streaming` job succeeds with the row
   in place and the RCON guard left saves enabled.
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
