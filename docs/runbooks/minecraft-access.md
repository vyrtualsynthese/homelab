# Add or remove a Minecraft player, assign the role and keep the staff rules

> **In one line.** Two RCON commands over a `kubectl port-forward` give one account the vanilla
> whitelist and exactly one of five role groups, and the reverse two take that access away, in
> under five minutes; no player is left in the default group, given server operator, or given a
> role that reaches worlds they were not approved for.
>
> **Use it when** someone joins or leaves the Minecraft beta, changes role, or you check who may
> hold a staff account or Minecraft server operator · **Verified** 2026-12-17 for the add path —
> `whitelist add vsynthese` and `lp user vsynthese parent set admin` ran live on the beta and read
> back from `/data/whitelist.json` and LuckPerms (`admin` the only group); the remove path and the
> in-game join checks have not run yet ·
> **Kind:** how-to
>
> **Status:** pending — the add path ran live on 2026-12-17 (vsynthese, role `admin`); the remove
> path and the two-account in-game join checks are still to run.
>
> **Sources** `cluster/helm/minecraft/minecraft-server/automation/map.yml`,
> `cluster/helm/minecraft/minecraft-server/bootstrap/luckperms.txt`,
> `cluster/helm/minecraft/minecraft-server/values.yaml`,
> `cluster/helm/minecraft/minecraft-server/README.md`,
> `hack/minecraft_ops.py`, `docs/runbooks/minecraft-moderation.md`

## Where the list and the roles live

The whitelist is Paper's vanilla `whitelist.json` at `/data/whitelist.json` on the
`minecraft-server-data` claim on `streaming`; `values.yaml` keeps `ENABLE_WHITELIST` and
`ENFORCE_WHITELIST` true, so `server.properties` has `white-list=true` and
`enforce-whitelist=true`. The five role groups (`viewer`, `vip`, `friend`, `moderator`, `admin`) and
their permissions are generated from `cluster/helm/minecraft/minecraft-server/automation/map.yml`
into `bootstrap/luckperms.txt`, and LuckPerms stores each player's parent group on the same claim
under `/data`. Do not edit either file on the node; the commands below go through RCON so the
running server sees every change.

## Preconditions

RCON is a cluster-only `ClusterIP` Service on `25575` (no NodePort, no router forward). From an
admin kubeconfig, start a port-forward in one terminal and leave it running:

```bash
kubectl -n minecraft port-forward svc/minecraft-server-rcon 25575:25575
```

The read-only agent shells get `403` on `port-forward`, so a live change needs an admin session.
In a second terminal at the repository root, load the RCON password into the environment;
`hack/minecraft_ops.py` reads `MINECRAFT_RCON_PASSWORD` and defaults to `127.0.0.1:25575`:

```bash
set -a; . ~/.config/secrets/homelab.env; set +a
python3 hack/minecraft_ops.py rcon "whitelist list"
python3 hack/minecraft_ops.py rcon "lp listgroups"
```

- The first command answers with the current whitelist entries (`There are no whitelisted players`
  before the first add). A connection or authentication error means the pod is off or the port
  forward is not running; stop here.
- The second lists `viewer`, `vip`, `friend`, `moderator` and `admin`. If the groups are missing,
  the generated bootstrap has not been run on this server; run
  `python3 hack/minecraft_ops.py bootstrap` from an admin session first.
- You have the exact Java account name and the role the operator approved. Only the operator
  approves access and the role; the operator, or an agent acting on their instruction, runs the
  commands. Run `bootstrap/worlds.txt` before adding anyone: `community` exists only after that and
  a first join would otherwise land in the primary `world`.

## The access model and the role matrix

The beta is invite-only: friends are always allowlisted; viewers and VIPs are approved by hand or
during an announced event; the whitelist remains required for every ordinary account; and public
open access is a later explicit operator change. The full access model is in
[the Minecraft explanation page](../how-it-works/minecraft.md#beta-status-whitelist-and-reset).

Every whitelisted account gets exactly one of five role groups. All five keep
`multiverse.access.world` denied (the non-playable primary save), build only inside claims in the
lobby and in the wilderness in the farm through `towny.wild.*` (denied in every lobby, allowed in
`farm_s1*`), receive the one-way mailbox permissions, and have `/grave teleport` denied.

| Role group | Lobby worlds allowed | Farm world | Who it is for |
|---|---|---|---|
| `viewer` | `community` | `farm_s1` | an approved channel viewer, no VIP |
| `vip` | `community`, `vip` | `farm_s1` | a subscriber/VIP, not a personal friend |
| `friend` | `friends`, `community`, `vip` | `farm_s1` | a personal friend, in the private `Amis` world |
| `moderator` | `friends`, `community`, `vip` | `farm_s1` | a named moderation staff member; replaces the player's `viewer`/`vip`/`friend` group and moderates through LibertyBans and Prism |
| `admin` | `friends`, `community`, `vip` | `farm_s1` | the operator's administration account; everything `moderator` has plus IP management and config reload; still not server operator |

Assign a role with LuckPerms' `parent set`, not `parent add`: `parent set` replaces every existing
parent group with the one named, while `parent add` would stack another role on top and could open
a world the account was not approved for. Never leave a whitelisted account in `default` or with two
role groups. The moderation commands, evidence rules and appeal procedure for `moderator` and
`admin` are in [the moderation runbook](minecraft-moderation.md). A change to the role matrix is
made in `automation/map.yml`, rendered with `python3 hack/minecraft_automation.py render`, and the
generated `bootstrap/luckperms.txt` is committed with it.

## Add or change a player

Target: under five minutes from the approved account and role to the verified whitelist entry and
role group. The player does not need to be online.

```bash
ACCOUNT=<account>
ROLE=<viewer|vip|friend|moderator|admin>

python3 hack/minecraft_ops.py rcon "whitelist add $ACCOUNT"
python3 hack/minecraft_ops.py rcon "lp user $ACCOUNT parent set $ROLE"
```

`whitelist add` stores the profile in `/data/whitelist.json`; `ENFORCE_WHITELIST` applies it without
a restart. `lp user ... parent set` makes `$ROLE` the account's only parent group, which is also how
a role change is done: rerun the second command with the new role, and do not touch the whitelist.

Verify the whitelist over RCON. A LuckPerms command runs over RCON but returns no chat reply on the
live beta (Paper 26.3, LuckPerms 5.5.96; measured 2026-12-17), so read the role from a copy of
LuckPerms' H2 database:

```bash
python3 hack/minecraft_ops.py rcon "whitelist list"
kubectl -n minecraft exec deploy/minecraft-server -- sh -c '
  cp /data/plugins/LuckPerms/luckperms-h2-v2.mv.db /tmp/lp.mv.db
  java -cp /data/plugins/LuckPerms/libs/h2-driver-2.1.214.jar \
    org.h2.tools.Shell -url jdbc:h2:/tmp/lp \
    -sql "SELECT USERNAME, PRIMARY_GROUP FROM LUCKPERMS_PLAYERS; SELECT PERMISSION FROM LUCKPERMS_USER_PERMISSIONS;"'
```

The whitelist answer names the account; `LUCKPERMS_PLAYERS` shows `$ACCOUNT` with `$ROLE` as
`PRIMARY_GROUP`, and `LUCKPERMS_USER_PERMISSIONS` holds only `group.$ROLE` (no other role group or
`default`).

## Remove a player

Target: under five minutes from the decision to the account refused at join. Removing a player cuts
their access; it does not delete their builds, claims, inventory or grave.

```bash
ACCOUNT=<account>
ROLE=<the role group currently assigned>

python3 hack/minecraft_ops.py rcon "whitelist remove $ACCOUNT"
python3 hack/minecraft_ops.py rcon "whitelist reload"
python3 hack/minecraft_ops.py rcon "lp user $ACCOUNT parent remove $ROLE"
```

With `enforce-whitelist=true`, `whitelist reload` disconnects a player who is still online and not on
the list, so an online account is removed immediately rather than at its next join. Verify with
`whitelist list` (the account is absent) and the LuckPerms database copy above (the role group is
gone).

## Verify in game

The live in-game join checks still need a real Microsoft account client, coordinated with `/tasks/423`:

- Have an unlisted account that is **not** in `OPS` try to join. It must be refused with a
  not-whitelisted message. Do not use a server operator as the unlisted probe: Java operators always
  bypass the whitelist, even when absent from `whitelist.json`.
- Have a whitelisted friend or VIP join. The first join lands in `community`, never the primary
  `world`. A `viewer` or `vip` cannot enter `friends` (`/mvtp friends` is refused), while a `friend`,
  `moderator` or `admin` can enter it, and nobody can enter the primary `world`.
- Read back `lp user <account> info` for each test account and confirm one role group only.

## Rollback

- **Wrong role:** rerun `python3 hack/minecraft_ops.py rcon "lp user $ACCOUNT parent set <correct role>"`.
  The whitelist entry stays.
- **Wrong account:** run the removal steps above; the account stops joining, and its old data is
  untouched if it is added back later under the same Java account.
- **Removed by mistake:** rerun the add steps with the original role.

## Staff rules

- Every staff member uses their own Microsoft account with two-factor authentication enabled. No
  shared or borrowed account, and one account per person, so every action is attributable.
- Minecraft server operator (`OPS`) is the named list in
  `cluster/helm/minecraft/minecraft-server/values.yaml` under `env.OPS`; it is currently `vsynthese`.
  Change it only through a chart pull request, never with an in-game `/op`, and keep it limited to
  named people. An account in `OPS` can join without being on the whitelist and holds console-level
  authority, so never use `OPS` as a shortcut for a player's access.
- The staff role group is `moderator` for named people who answer reports; it replaces the player's
  `viewer`/`vip`/`friend` group and carries LibertyBans and Prism permissions without IP targeting or
  operator status. `admin` is the operator's administration account with the full `libertybans.*`
  and `prism.*` trees. No player receives `moderator`, `admin` or server operator without the
  operator's decision. The permissions, commands and evidence rules are in
  [the moderation runbook](minecraft-moderation.md).
