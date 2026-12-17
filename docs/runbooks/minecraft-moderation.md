# Moderate a Minecraft player, preserve the evidence and record the appeal

> **In one line.** A report from Discord or in-game `/helpop` is answered by a non-op `moderator`
> through LibertyBans (mutes, bans, warnings, kicks) and Prism (lookup and rollback), with the
> evidence kept in Prism, Loki and the Discord case thread and the appeal decided by a second
> staff member and recorded in the same thread.
>
> **Use it when** a player reports chat, grief or cheating, a punishment has to be applied or
> lifted, or a punished player asks for an appeal · **Verified** pending — the chart and rendered
> command lists were checked on 2026-12-16, but the server is still at `replicaCount: 0` and no
> moderator has run this on the beta · **Kind:** how-to
>
> **Sources** `cluster/helm/minecraft/minecraft-server/values.yaml`,
> `cluster/helm/minecraft/minecraft-server/config/plugins/LibertyBans/config.yml`,
> `cluster/helm/minecraft/minecraft-server/config/commands.yml`,
> `cluster/helm/minecraft/minecraft-server/automation/map.yml`,
> `cluster/helm/minecraft/minecraft-server/bootstrap/luckperms.txt`,
> `cluster/helm/minecraft/minecraft-server/README.md`,
> `docs/how-it-works/minecraft.md`, `cluster/helm/monitoring/loki/values.yaml`

**Destructive.** A mute silences the player's chat; a kick disconnects them; a ban bars their
UUID from joining; a Prism rollback changes blocks in the world. Every one of them is recorded in
LibertyBans or Prism and can be undone, but blocks restored by a rollback can overwrite later
building and a ban can lock out an innocent player sharing an address, which is why moderator
permissions never include IP targeting or operator status. Do not issue a punishment or rollback
until the case thread exists and the evidence is captured.

**Status: pending.** The chart is ready and has not booted: `replicaCount: 0`. The first run is
part of the beta verification on card #423, and it must record here what a test non-admin
moderator saw when muting and banning a test account. Until then this page is the procedure to
follow, not a proved run.

## Roles, commands and why this plugin set

Staff are ordinary player accounts in one LuckPerms group from `automation/map.yml`. Nobody in a
role group is server operator: `OPS` names only `vsynthese` in `values.yaml`, and the roles carry
the explicit permissions in `bootstrap/luckperms.txt`.

| Role | Who | Moderation abilities |
|---|---|---|
| `moderator` | named staff who answer reports; replaces the player's `viewer`/`vip`/`friend` group | LibertyBans ban, mute, warn and kick on UUIDs, undo them, read histories; Prism lookup, preview and rollback/restore; all playable worlds, never primary `world` |
| `admin` | the operator's administration account | everything `moderator` has plus the full `libertybans.*` and `prism.*` trees, including IP management and config reload |
| `viewer`, `vip`, `friend` | players | no LibertyBans or Prism command permissions; explicitly denied `libertybans.commands`, `prism.lookup` and `prism.modify` |

**Why LibertyBans 1.1.4.** Paper's vanilla `/ban` and `/kick` have no mute, no timed punishment, no
history and no appeal record. LibertyBans 1.1.4 is the maintained open-source punishment plugin
(AGPL-3.0-or-later, upstream metadata lists Paper 26.2 and it enabled on our local Paper 26.3 start, released 2026-07-04, French messages bundled as
`messages_fr.yml`), keeps every punishment in one local HyperSQL database and enforces chat mutes.
It replaces the vanilla commands and is pinned with its SHA-256 in the chart's `plugins` list; `config/commands.yml` routes every
moderation alias to it because Paper can otherwise pick either the vanilla or the plugin command
at random. No separate jail plugin is added: Towny's built-in jail belongs to a town mayor and its
cells, not to server staff, and the moderation set needs temporary removal (mute, kick, tempban)
rather than a jail. No custom Java plugin is involved.

The commands a moderator uses, all stored in LibertyBans (`/history <joueur>` shows the record):

| Task | Command |
|---|---|
| Mute temporarily | `/mute <joueur> <temps> <raison>` — for example `/mute Alex 2h Insultes répétées` |
| Mute permanently | `/mute <joueur> <raison>` |
| Lift a mute | `/unmute <joueur>` |
| Kick | `/kick <joueur> <raison>` |
| Ban temporarily | `/ban <joueur> <temps> <raison>` — for example `/ban Alex 7d Grief volontaire` |
| Ban permanently | `/ban <joueur> <raison>` |
| Lift a ban | `/unban <joueur>` |
| Warn | `/warn <joueur> <raison>` |
| Read the record | `/history <joueur>`, `/banlist`, `/mutelist`, `/warns <joueur>`, `/blame <moderateur>` |

Times use LibertyBans' units: `m` minutes, `h` hours, `d` days, `mo` months. Time and dates are in
`Europe/Paris`; the plugin messages are French.

Block evidence and recovery use Prism. A moderator runs `/prism lookup p:<joueur>` (add radius,
world, action or `since:<moment>` parameters with Tab completion), `/prism near` to read around the
standing position, `/prism preview-rollback p:<joueur>` to see what a rollback would change, then
`/prism preview-apply` to apply it or `/prism preview-cancel` to discard it. The preview step is
not optional: a rollback changes real blocks and preview is the check before it.

## Preconditions

- The server is running the beta (`replicaCount: 1`), and you can join the world where the report
  happened. While the server is at `replicaCount: 0` this procedure cannot run.
- Your account is in the `moderator` or `admin` group, not `default` and not operator. Check with
  `/lp user <vous> info` and `/lp user <vous> permission check libertybans.commands`; both must
  answer true. An operator grants the role from the console or an admin account with
  `lp user <joueur> parent set moderator` (this replaces the player's previous role group; a
  moderator does not also keep `viewer`/`vip`/`friend`), then re-runs `python3 hack/minecraft_ops.py
  bootstrap` from an admin session with `kubectl -n minecraft port-forward svc/minecraft-server-rcon
  25575:25575` running if the role perms are not yet present.
- You can see the Discord server and its two staff-visible channels, `#signalements-minecraft` for
  reports and `#appels-minecraft` for appeals. These are operator-owned channels, not files in this
  repository; create them before opening the beta and put the handoff message below in the
  Minecraft rules channel.
- Prism's retention is configured to 30 days (card #419) in
  `config/plugins/prism/prism.conf`: `prism purge start before:30d --nodefaults` runs daily at
  03:00, matching Loki's `retention_period: 720h`
  (`cluster/helm/monitoring/loki/values.yaml`) and the appeal window. Its SQLite database lives at
  `/data/plugins/prism/prism.db` on the `minecraft-server-data` claim. Confirm that path and the
  purge schedule on the first live beta boot; a rehearsal on a disposable Paper 26.2 copy (before the 26.3 upgrade) rolled
  back a ten-minute window of two-account block changes and is recorded on card #419 and in the
  chart README.

## Step 1 — Receive the report and open a case thread

A player reports in game with `/helpop <message>` (Strings' protected help channel, also reachable
as `?`), or through the Discord `#signalements-minecraft` channel when they cannot join or wish to
attach a screenshot. The report needs the accused name, the world, the time (Europe/Paris) and what
happened; the reporter does not need to prove it.

Open one thread in `#signalements-minecraft` named `cas-<AAAA-MM-JJ>-<joueur>` and post the
reporter's account there. Move the conversation out of the public channel: do not accuse a player
in public and do not quote a private report there. If the report arrived by `/helpop`, copy the
line into the thread before it scrolls away.

## Step 2 — Preserve the evidence before acting

Capture all three kinds of evidence in the thread, in this order:

1. **Chat and screenshots.** Copy the messages or screenshot them into the thread while you are
   still online. Strings logs chat to the server console, but the copy is faster than a log query
   and does not depend on retention.
2. **Server log in Loki.** Open Grafana Explore on the Loki datasource, select
   `{namespace="minecraft"}` and search the player name or the time window. Loki keeps 30 days
   (`retention_period: 720h`), so read it before the 30-day window closes. `ENABLE_ROLLING_LOGS` is
   on, but Paper's local log files are inside the pod, not the case record. The managed
   `log4j2.xml` sends INFO console lines only for joins/leaves, player commands and
   moderation; other INFO lines such as ordinary chat stay in the pod-local file, so copy
   chat into the case thread from the client rather than relying on Loki for it.
3. **Prism block and container history.** Run `/prism lookup p:<joueur>` with the world and time
   window, and for grief check `/prism near` at the damaged place. Note the result in the thread;
   do not roll back yet. Screenshot or record the lookup result so the case still carries it if
   Prism's retention (card #419) is shorter than the appeal window.

State the retention in the thread: Loki keeps 30 days and Prism is configured to at least 30 days
by card #419. LibertyBans keeps `/history`, `/banlist`, `/mutelist` and `/warns` in its database on
`minecraft-server-data` until the operator purges them; the claim is not in the backup matrix yet
(it is added after first boot, per the chart README), so a lost claim loses the punishment record
too. Keep the Discord thread open for 30 days after the decision so an appeal can still be read
against the evidence; once a thread is archived, reopen it rather than starting a fresh case.

**Limitation to record in the thread.** StringsModeration's cooldown, URL whitelist and banned-word
filters cover only Strings channels (proximity, world, global). TownyChat town/nation chat
(`/vchat`, `/nchat`) has only its own 3-second spam delay and no hook into StringsModeration, and
Strings' staff/helpop channels have no filter. A mute from LibertyBans must be checked on both
Strings and TownyChat channels during the beta; if any channel still lets a muted player speak,
record it as a beta finding and keep the player under manual moderation until fixed.

## Step 3 — Apply the least punishment that fits

Choose the lowest rung that stops the behaviour:

| Behaviour | First response | If it repeats |
|---|---|---|
| Insult, spam, link or first chat rule breach | `/warn` | `/mute <joueur> 1h <raison>`, then longer mutes |
| Repeated chat abuse after a mute | `/mute <joueur> 1d <raison>` | permanent `/mute <joueur> <raison>`, decided with `admin` |
| Minor disruption or AFK blocking | `/kick <joueur> <raison>` | mute or temporary ban |
| Claimed grief, theft or block damage confirmed by Prism | rollback the damaged window with `/prism preview-rollback` then `/prism preview-apply`; `/warn` or temporary `/ban` | longer temporary ban, then permanent ban with `admin` |
| Cheating, ban evasion or deliberate serious grief | temporary `/ban <joueur> 7d <raison>` | permanent `/ban <joueur> <raison>` with `admin` |

Write the command, its result and the punishment identifier in the thread. Use UUID-targeted
commands only; a moderator does not have IP-ban permission on purpose, because an IP ban also
catches family or friends on a shared address. A moderator does not use `-s` (silent) — the record
stays visible to staff and the appeal record depends on it. A permanent ban or a punishment longer
than seven days needs `admin` agreement in the thread before you run it.

Prism rollback is for confirmed block/container damage, never for unclaimed wilderness:
`/prism preview-rollback p:<joueur>` first, read what will change, then `/prism preview-apply`; use
`/prism preview-cancel` if the preview includes a legitimate neighbour's building. Do not roll back
across a town claim without checking with its mayor or `admin`.

## Step 4 — Hear and record the appeal

A punished player appeals in `#appels-minecraft` (or asks staff in that channel if they cannot
join it). The appeal is heard by a **different** staff member from the one who issued the
punishment: an `admin`, or another `moderator` when an `admin` issued it; if only one staff member
exists, the appeal waits for the operator. The issuer may answer questions in the thread but does
not decide their own appeal.

1. Find the original case thread and reopen or link it from the appeal.
2. Read the record with `/history <joueur>` and the case evidence. Check whether the punishment was
   for a rule the player could have known from the Discord handoff and `/rules`.
3. Decide and write in the thread: `Appel — <confirme|reduit|annule> — <date Europe/Paris> —
   <motif en une phrase> — decide par <moderateur/admin>`. The player receives the answer in
   `#appels-minecraft`.
4. Apply the lift with `/unmute <joueur>` or `/unban <joueur>` when the appeal succeeds or reduces
   the duration; LibertyBans records the undo, and `/history <joueur>` shows both the punishment and
   the undo. Do not delete the thread or the punishment record.
5. Keep the thread for 30 days after the appeal decision. After that it can be archived; Loki and
   Prism retain their copy only for their own retention window.

A skipped or refused appeal is still recorded with the reason. An `admin` or the operator can
overturn an appeal; the decision and the command are always in the thread.

## Verify

As the moderator account (non-admin, non-op):

```text
/lp user <vous> info                         → group moderator, no admin group
/lp user <vous> permission check libertybans.commands   → true
```

With a test account on the beta, run each line and observe the outcome, then record the date and
result in this page when the procedure is proved:

```text
/mute <test> 5m test de modération            → the test account cannot chat on Strings proximity/world/global or TownyChat /vchat
/history <test>                                → the mute is listed with your name as operator
/unmute <test>                                 → the test account can chat again; /history shows the undo
/ban <test> 5m test de bannissement            → the test account is disconnected and cannot rejoin
/unban <test>                                  → the test account rejoins; /history shows the ban and undo
/prism lookup p:<test>                         → recent block activity appears and is previewed
```

Success is a test account that cannot chat while muted, cannot join while banned, rejoins after
the undo, and a `/history` line for each action with the moderator as operator. If a muted player
can still talk on a TownyChat channel, record the limitation above and do not mark this page
proved until it is fixed. If a non-admin moderator sees a permission refusal, compare
`bootstrap/luckperms.txt` with the live groups and rerun `python3 hack/minecraft_ops.py bootstrap`
with an operator session (admin kubeconfig and the RCON port-forward running); do not grant op as a
workaround.

## Rollback

Every action in this page has a named inverse: `/unmute <joueur>` lifts a mute, `/unban <joueur>`
lifts a ban, `/warn` can be undone with `/unwarn <joueur>` (per `libertybans.warn.undo.target.uuid`),
and Prism's `/prism restore` or an `/prism rollback` restores the opposite change. A kick has no
inverse, only an apology and an unban if the player was banned afterwards. If the wrong player was
punished, lift it immediately and write the correction in the case thread; do not delete the
record. If a Prism rollback restored the wrong blocks, run `/prism preview-rollback` against the
same query or `/prism restore` to put them back, and record both operations in the thread.

## Discord handoff

The operator posts this in the Discord Minecraft rules channel (the channel is outside the
repository; the runbook is the source this message points to):

> **Règles et modération Minecraft** — Le serveur est en bêta sur invitation uniquement : la
> whitelist reste obligatoire et l'accès se demande dans ce Discord. Les règles complètes et le
> guide en jeu sont accessibles avec `/trigger aide`. Pour signaler un problème en jeu, utilisez
> `/helpop <message>` ; depuis Discord, ouvrez un message dans `#signalements-minecraft` avec le nom
> du joueur, le monde, l'heure et une capture si possible. Un modérateur ouvrira un dossier privé,
> gardera les preuves (journal du serveur, Prism, captures) et appliquera l'avertissement, le mute,
> le kick ou le bannissement le plus juste. Vous pouvez faire appel dans `#appels-minecraft` ; un
> autre membre du personnel relit le dossier et répond. La procédure complète est publiée sur
> `https://docs.kub.internal/homelab/develop/runbooks/minecraft-moderation/` (accès interne).
