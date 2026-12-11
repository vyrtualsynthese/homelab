# When the cluster is gone

> **In one line.** The morning after a fire or a ransomware run: a laptop, the password manager and
> one OVH bucket in `GRA` with its copy at Scaleway are all that is left, and this page gets the data
> out of them and readable before anything is rebuilt.
>
> **Use it when** the cluster does not exist any more, the house is not available, one of the two
> providers is lost, or the backups need proving from outside the cluster · **Verified** 2026-12-12
> for the four OVH repositories, read from this laptop with no cluster and values taken from
> Bitwarden; 2026-12-10 for the second copy, created, filled and drilled from
> [`backup-mirror.md`](backup-mirror.md), and for the item read by its id · **Kind:** how-to
>
> **Sources** `docs/secrets.md`, `docs/how-it-works/backups.md`, `cluster/helm/backup/values.yaml`,
> [`backup-mirror.md`](backup-mirror.md)

Every other restore page assumes a cluster that still stands: a restic pod in `backup`, the
`backup-restic` Secret, `kubectl` answering. [`restore.md`](restore.md) is that page. This one
assumes none of it — no cluster, no Secret, no `kubectl`, possibly no house.

What survives both cases is the buckets and the keys, and only if the keys were somewhere else. That
is the whole subject.

## The chain of keys

Six secrets stand between a dead cluster and readable data. Each has a failure domain: where a copy
exists that the house cannot take with it.

| Secret | Where a copy lives today | Failure domain | If it is lost |
|---|---|---|---|
| restic repository password | Bitwarden, item `homelab-backup-last-resort`, id `37b7e624-1994-4b2e-87e0-b50a0016273f` (Homelab folder, re-prompt on) | cloud vault | the bucket is ciphertext; nothing on this page works |
| OVH S3 key pair for the bucket | the same vault item, and the `backup-restic` Secret in the cluster | cloud vault | without it the bucket cannot be opened, though the data is intact |
| mirror repository password (`MIRROR_PASSWORD`) | Bitwarden, item `scaleway-homelab-backup` (Homelab folder) | cloud vault | the second copy is ciphertext; the OVH side still opens |
| Scaleway S3 key pair for the mirror bucket | the same item, and the `backup-mirror` Secret in the cluster | cloud vault | the mirror cannot be read here, though its data is intact |
| K3s server token (`/var/lib/rancher/k3s/server/token`) | the same vault item, field `K3S_SERVER_TOKEN` | cloud vault | an etcd snapshot opens to garbage: it is encrypted under a key derived from the token |
| Bitwarden master password and 2FA recovery codes | the master password and the two-step login recovery code on paper, kept offline | paper, away from the network | every row above is sealed behind it |

Two honest statements about that table.

**The vault copy is hours old.** Until 2026-11-22 Bitwarden held neither the repository password nor
a K3s token: the note that reads like a backup note ("Kluster Backup codes") is the retired AWS and
syncthing setup, and its passwords do not open this bucket. `secrets.md` promised "the password
manager, plus one sealed paper copy": the first half was false until 2026-11-22, and the second is the
operator's paper copy of the vault's master password and recovery code, which nothing in this
repository can check.

**There is one vault, and the vault is the whole chain.** Losing access to Bitwarden loses the
backups as completely as losing the bucket, and it loses the copy at Scaleway with them, because the
mirror's password is in the same vault. That is why the first five rows above have the same failure
domain and why the yearly proof in the last section exists. The chain does leave the vault in
exactly one place — that paper copy — and it is a single page in a single place.

The OVH S3 key pair can be rebuilt: it is an output of `infra-main`'s `ovh/backup` stack, so with
the OVH API key and the state bucket's own pair,

```bash
cd infra-main/infra-main/ovh
tofu output -raw access_key_id
tofu output -raw secret_access_key
```

prints it again. Neither restic password has such a path — each is generated once and never derived
from anything.

## What a compromised cluster can still do

The cluster holds the bucket's S3 pair, because the backup jobs need it. Whoever reads the
`backup-restic` Secret can run `restic forget --prune` and delete the history the bucket holds. No
monitoring on this page repairs that.

The decision on 2026-11-22 is **object versioning with a 30-day window on previous versions**: a
delete becomes a marker, the bytes live on for thirty days, and the backup user cannot delete a
version permanently. **It is in force:** versioning was switched on at 01:29Z and two lifecycle rules
were applied at 02:43Z — `expire-noncurrent-after-30-days` (`NoncurrentVersionExpiration: 30`) and
`expire-delete-markers` (`ExpiredObjectDeleteMarker: true`) — and read back through the OVH API. The
cluster's credential still cannot purge history inside that window; the account owner can.

The second copy survives losing the OVH account, not just the cluster: the four cluster repositories
are copied every night at 07:00 into `ashudev-homelab-backup-2` at Scaleway (Paris), re-encrypted
under the mirror's own password, and pruned by the same Sunday pass. The cluster holds that password
and the Scaleway key too, in `backup-mirror`, read by `backup-copy` and `backup-prune` alone — so
whoever reads that Secret can prune the mirror as well, and the same 30-day versioning window is
what bounds it.

What defeats both copies at once: the vault, which holds both passwords, and the Scaleway project or
bucket, whose deletion removes the copy outright. `restic copy` never deletes, so a mirror whose
copy job stops is stale rather than gone — `BackupCopyStale` is the rule that says so.

## Before you start

- A laptop, any operating system. Nothing else in this section needs the homelab.
- The Bitwarden CLI, `bw`, signed in and unlocked: `bw status` says `unlocked`, and `bw unlock --raw`
  prints the session key to export as `BW_SESSION` if it does not. Without it, every `bw get item`
  below fails and the values come back empty.
- `jq`, to read one field out of a vault item.
- `restic` and `rclone`. The jobs run `0.19.1` and the 2026-11-22 proof used `0.18.0`; both read
  these repositories. It is one static binary: take it from
  `https://github.com/restic/restic/releases` and put it on the `PATH`. The mirror is read through
  `rclone`, so that binary is needed for the second copy alone.
- Two Bitwarden items: `homelab-backup-last-resort`, id
  `37b7e624-1994-4b2e-87e0-b50a0016273f` (the primary's password and OVH pair), and
  `scaleway-homelab-backup`, id `c754e14e-78bd-403b-a44f-b50f000b8a1d` (the mirror's password and
  Scaleway pair). Both need the master password and the 2FA device.
- About 30 GB free disk. The four OVH repositories settle between 15 and 25 GB, and the mirror held
  9.46 GiB on 2026-12-10, so one repository at a time from either side fits.

**Read the items by id.** `homelab-backup-last-resort` is also written in the notes of `homelab-env`
and `homelab-keys-env`, so `bw get item homelab-backup-last-resort` answers `More than one result was
found` and lists three items — the count on 2026-12-10. Both items are secure notes, not logins, so
there is no login password to read: `bw get password` answers `Not found` whatever id you give it. A
value is a hidden field, and an id is what selects an item.

## Step 1 — prove the password before pulling anything

Set the three values this step needs from the vault, by id. Nothing below reads a file on the
homelab, and nothing needs `kubectl`.

```bash
LAST_RESORT=37b7e624-1994-4b2e-87e0-b50a0016273f
field() {  # field <item-id> <field-name>
  local v
  v=$(bw get item "$1" | jq -r --arg n "$2" '.fields[] | select(.name == $n) | .value')
  [ -n "$v" ] || echo "empty field $2 — is the vault unlocked? (bw status)" >&2
  printf '%s' "$v"
}

export RESTIC_PASSWORD="$(field "$LAST_RESORT" RESTIC_PASSWORD)"
export AWS_ACCESS_KEY_ID="$(field "$LAST_RESORT" S3_ACCESS_KEY_ID)"
export AWS_SECRET_ACCESS_KEY="$(field "$LAST_RESORT" S3_SECRET_ACCESS_KEY)"
export AWS_DEFAULT_REGION=gra
export RESTIC_CACHE_DIR="$HOME/.cache/restic"

export NODES_NAS=s3:https://s3.gra.io.cloud.ovh.net/ashudev-homelab-backup/nodes-nas
export NODES_NUC0=s3:https://s3.gra.io.cloud.ovh.net/ashudev-homelab-backup/nodes-nuc0
export NODES_STREAMING=s3:https://s3.gra.io.cloud.ovh.net/ashudev-homelab-backup/nodes-streaming
export NFS=s3:https://s3.gra.io.cloud.ovh.net/ashudev-homelab-backup/nfs

for r in "$NODES_NAS" "$NODES_NUC0" "$NODES_STREAMING" "$NFS"; do
  restic -r "$r" snapshots --latest 1
done
```

Success is one snapshot row per repository. The three values were read from the item by id on
2026-12-10, from this workstation and with no cluster access, and `nodes-nas` opened and listed its
snapshots — so that id and its three fields are all Step 1 needs from the homelab.

If `RESTIC_PASSWORD` came back empty, `bw` was locked or the field name is wrong: the `wrong password`
and `Access Denied` errors below are then symptoms, not causes.

What the 2026-11-22 run found, one line per repository, reformatted from `restic snapshots --json`:

```
nodes-nas       2026-11-22T00:33:45  44e80ca9   108.2 MiB
nodes-nuc0      2026-11-22T00:01:57  80f5025f   811.2 MiB
nodes-streaming 2026-11-22T00:31:27  d434572d   652.0 MiB
nfs             2026-11-21T06:00:12  c517d884    91.0 MiB
```

`Fatal: unable to open config file … Access Denied` means the key pair is the wrong one, not that the
data is gone: the state bucket's pair is in `keys.env` and opens nothing here. Take the bucket's own
pair from the vault, or re-derive it as above.

`wrong password` means the vault value and the repository disagree. Stop and find the right one;
no command below can work around it.

**The second copy, when the OVH side is gone or in doubt.** The four mirrors hold the same snapshots
under IDs of their own, because `restic copy` re-encrypts as it writes, so this is a separate read
with the mirror's password and the Scaleway key. `restic` calls `rclone` for an `rclone:`
repository; the remote `scw` exists only in the environment, so nothing needs a config file:

```bash
MIRROR=c754e14e-78bd-403b-a44f-b50f000b8a1d
export MIRROR_PASSWORD="$(field "$MIRROR" MIRROR_PASSWORD)"
export RCLONE_CONFIG_SCW_TYPE=s3
export RCLONE_CONFIG_SCW_PROVIDER=Scaleway
export RCLONE_CONFIG_SCW_REGION=fr-par
export RCLONE_CONFIG_SCW_ENDPOINT=https://s3.fr-par.scw.cloud
export RCLONE_CONFIG_SCW_ACCESS_KEY_ID="$(field "$MIRROR" SCW_S3_ACCESS_KEY)"
export RCLONE_CONFIG_SCW_SECRET_ACCESS_KEY="$(field "$MIRROR" SCW_S3_SECRET_KEY)"
export RCLONE_CONFIG_SCW_NO_CHECK_BUCKET=true

for s in nodes-nas nodes-nuc0 nodes-streaming nfs; do
  RESTIC_PASSWORD="$MIRROR_PASSWORD" \
    restic -r "rclone:scw:ashudev-homelab-backup-2/$s" -o rclone.program=rclone snapshots --latest 1
done
```

`wrong password` here is the mirror's own value, never the primary's: a stolen OVH password cannot
open the copy, and the primary's password cannot open it either. `Access Denied` is the Scaleway
pair. A stream that answers `Fatal: unable to open config file` while the others list snapshots has
no mirror; `backup-copy` fails on that stream rather than skipping it, so this is a copy that never
ran, not a password to hunt for. How a restore from the mirror is carried out is
[`backup-mirror.md`](backup-mirror.md#restoring-from-the-mirror), and every step below works the same
way with the mirrored address in place of the OVH one.

## Step 2 — pull the data out, and check it

Restore onto the laptop's disk, one small piece at a time. This reads only; it writes nothing back to
the bucket.

```bash
# the SQLite copy lives in the node stream
restic -r "$NODES_STREAMING" restore latest --target ~/restore \
  --include '/staging/claims/media-stack/sonarr-config'

# the Syncthing file lives in the NFS stream
restic -r "$NFS" restore latest --target ~/restore \
  --include '/mnt/storage/nfs/syncthing/Photos/Argentique/IMG_20240121_0008.jpg'
```

Then verify **two** things, because a restore that has not been read is not a restore.

**A file, by hash.** The Syncthing photo the drill in `restore.md` used is a reference that outlives
the cluster:

```bash
sha256sum ~/restore/mnt/storage/nfs/syncthing/Photos/Argentique/IMG_20240121_0008.jpg
# 2026-11-21 recorded: a90eb14a…  — a different hash means this is not the file the drill saw
```

**A database, by SQLite's own check.** The staged copy is the consistent one; the live file was being
written while the job read it.

```bash
python3 - <<'EOF'
import sqlite3
db = sqlite3.connect("/home/<you>/restore/staging/claims/media-stack/sonarr-config/sonarr.db")
print("integrity:", db.execute("pragma integrity_check").fetchone()[0])
print("series:", db.execute("select count(*) from Series").fetchone()[0])
EOF
```

Success is `integrity: ok` and a series count that is plausible. On 2026-11-21 it was 103 series and
6 212 episodes; a count far below that means an older snapshot was restored, not a broken one.

The PostgreSQL dumps are the other half: `globals.sql` and one `<database>-<UTC>.dump` per database,
under `nodes-nas`. They are read by `pg_restore`, so nothing checks them on the laptop; their check
is the one in `postgres-restore.md`, once an instance exists.

**End with an unlock.** The restores above each take a lock on the repository, and restic releases it
only when the process exits cleanly — a closed laptop lid or a killed shell leaves it behind:

```bash
for r in "$NODES_NAS" "$NODES_NUC0" "$NODES_STREAMING" "$NFS"; do restic -r "$r" unlock; done
```

A read from a mirror takes a lock on that repository too, so repeat it with `RESTIC_PASSWORD` set to
`$MIRROR_PASSWORD` and `rclone:scw:ashudev-homelab-backup-2/<stream>` as the repository.

This is not housekeeping. The 2026-11-22 laptop read left the `nfs` repository locked for ten hours,
and that afternoon's `backup-prune` failed on it: no retention was applied until the lock was cleared
by hand, and no alert covered a prune job that had never once succeeded. `unlock` clears such a lock
from any machine; when it reports a lock too fresh to judge as stale and nothing of yours is running,
`unlock --remove-all` is the escape hatch, only while no job writes to that repository.

## Step 3 — what the retention gives you, and what it does not

`backup-prune` runs on Sunday at noon. Every repository keeps one snapshot a day for a week, one a
week for a month, one a month for a year. The `nfs` repository goes further — the photos, the
documents and the koillection uploads are the data no source can re-supply — and keeps two years of
monthly snapshots and ten years of yearly ones. The same pass keeps each mirror with the same flags,
because `restic copy` never deletes and a mirror left alone would keep every snapshot ever taken.

| The data you want | Where it is |
|---|---|
| the last week | a nightly snapshot |
| the last month | a weekly snapshot |
| the last year | a monthly snapshot, and nothing finer |
| the last two years | a monthly snapshot, `nfs` only |
| years three to ten | a yearly snapshot, `nfs` only |
| older than that | gone, by the retention policy |

So a loss discovered three weeks later still has a weekly snapshot; one discovered five weeks later
has a monthly. On the three node repositories, nothing recovered from this bucket is older than a
year; on `nfs`, nothing is older than ten.

Cost is not a consideration at this point: egress from OVH is free, so a full restore costs time. At a
typical home line, 25 GB is under an hour. Start with `nodes-nas` (the dumps, 108 MiB) and
`nodes-nuc0` (the claims and the node's `/etc`, 811 MiB); `nodes-streaming` is 9.4 GB and the `nfs`
repository is the slow one. A read from the mirror is inside Scaleway's 75 GB of free egress a month,
which is measured on the same page that prices the bucket,
[`how-it-works/backups.md`](../how-it-works/backups.md).

## Step 4 — the rebuild order, and only after the data is out

The order is not negotiable, and every step assumes the previous one:

1. **Nothing.** Restore and verify everything first. A rebuild started early overwrites the disk the
   old data might still be on.
2. **One host, then K3s, with the token from the vault in place first.** The token is what makes an
   etcd snapshot readable; installing a new one and restoring afterwards produces a cluster whose
   Secrets are noise.
3. **The Secrets** from [`../secrets.md`](../secrets.md), before ArgoCD syncs anything. A missing
   Secret is a pod in `CreateContainerConfigError`, not a failed sync.
4. **etcd**, if it is being restored at all, from [`restore-etcd.md`](restore-etcd.md). It has been
   rehearsed on a throwaway single-node K3s, not against the real servers: the design is proved, the
   rejoin of the other two is not. Passing the token from the vault is what makes the snapshot
   readable; a fresh token gives a restore that stops at once.
5. **`globals.sql` before any database dump.** The dump's objects belong to roles a fresh instance
   does not have.
6. **Claims before the applications that write to them**, then the applications, then ArgoCD syncing
   `develop`.
7. **Expect the last day of changes to be missing**, twice over: once because the last snapshot is up
   to 24 hours old, and once because the rebuild itself takes a day.

## Step 5 — the minimum hardware

Two different questions, two different answers.

**To make the data readable:** a laptop, 30 GB free, and the restic binary. That is all. Anything
that can run `restic restore` and open a SQLite file can read this bucket, including a borrowed
machine.

**To have a working cluster again:** one x86 machine, 32 GB of RAM, a 1 TB SSD, and the disks that
hold the data. The five-node split in this homelab is about *placement* — the GPU on `streaming`, the
disks on `nas`, the catalogue on `nuc0` — not about a floor. One node runs K3s, `local-path`, the NFS
export and the applications together, and it will be slower and will not transcode video without a
GPU. `nuc0`'s catalogue alone sits at about 28.5 GB of its 32, so a single node should carry the
applications that matter and not all of them; the rest wait.

## Step 6 — what is gone, and must not be chased

By the operator's decision, and each one was weighed against its size:

| Gone | Why it stayed out |
|---|---|
| the music, the media library, the stash library, downloads | bulk data a source can re-supply, and far larger than everything else combined |
| the books library (22 GB) | dropped on 2026-11-20: re-acquiring a book is possible, and it was the single largest thing in scope |
| Loki logs, Prometheus metrics | rebuilt by what writes them; the history was not worth the bill |
| the two edge Pis' own state | not gone, and not here: each host writes its own `edge-rbp0` or `edge-rbp1` repository on its own timer since 2026-11-26. Neither is in the second copy, and this page does not carry their restore procedure |
| poster art, thumbnails, caches, application logs | rebuilt from the metadata providers on the next refresh |

What is left is the part a rebuild cannot invent: application configuration, the databases and their
roles, syncthing, koillection's uploads, the ACME certificate store and the cluster's object state.

## Step 7 — the yearly proof

The copies are only worth what has been read from them. Once a year, **from a machine that is not the
homelab and with nothing copied off the homelab**, fetch both items from Bitwarden and run Step 1 for
all four OVH repositories and their four mirrors. One dated line here, no more.

No row below reads a mirror: the 2026-11-22 run predates the copy, so the first proof of the second
provider is still to be made.

| Date | From | Result | By |
|---|---|---|---|
| 2026-11-22 | this workstation, cluster not consulted | four repositories listed (`nodes-nas` `44e80ca9`, `nodes-nuc0` `80f5025f`, `nodes-streaming` `d434572d`, `nfs` `c517d884`) with values read from Bitwarden; a tree listing from `nfs` decrypted. **Caveat:** the vault item was written from this machine the same morning, so this proves the procedure and the credentials, not yet a second machine | opencode (agent) |
| 2026-12-10 | this workstation, cluster not consulted | the item read by id alone opened `nodes-nas`, and its `RESTIC_PASSWORD` is the value the `edge-rbp0.env` note carries. **Caveat:** same machine as the copies, so a credential check, not the yearly proof | opencode (agent) |

The line to add every year is the same shape, and the rule is that it must be run somewhere else. A
proof from the machine that holds the working copies is not a proof about the copy that matters.

## When it goes wrong

- **`Access Denied` on every repository** — the pair is the state bucket's, not this bucket's. The
  two are different users in `infra-main`; see Step 1.
- **`wrong password`** — the vault value and the repository disagree, or the field was edited. The
  bucket is fine; the value is the problem.
- **A repository lists snapshots from months ago and nothing recent** — the stream stopped advancing
  before the cluster died. Restore what is there, and know that the gap is real: it is what
  `BackupStreamStale` would have said, if anything had been left to alert.
- **The bucket is empty** — check the region and the bucket name first (`gra`,
  `ashudev-homelab-backup`); then the account. Then read the mirror, whose bucket is named in Step 1.
- **`Access Denied` on the four mirrors and nowhere else** — the Scaleway pair, not the OVH one; the
  two live in separate vault items, and each opens only its own provider.
- **No Bitwarden access at all** — this page stops here, for both copies: the mirror's password is in
  the same vault, so the second provider cannot open a door the first one's vault key does not. That
  is why the vault is the weakest link in the chain.
