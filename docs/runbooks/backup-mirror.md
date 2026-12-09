# The second copy of the backup, at Scaleway

> **In one line.** A laptop, `restic` and `rclone`, and the four cluster repositories copied into
> `ashudev-homelab-backup-2` at Scaleway (Paris) — created once from this page, then written every
> night by the `backup-copy` CronJob.
>
> **Use it when** the mirror has to be created or recreated, the copy job is red on a stream that has
> no mirror, or the versioning drill is due · **Verified** 2026-12-10: the four mirrors created and
> filled (18/23/26/45 snapshots, 9.46 GiB stored), the mirror prune run, and the versioning drill
> below carried out on `nodes-nas` · **Kind:** how-to
>
> **Sources** `cluster/helm/backup/values.yaml` (the `mirror:` block), `cluster/helm/backup/templates/cronjob-copy.yaml`,
> [the bucket and its versioning](https://github.com/vyrtualsynthese/infra-main/blob/develop/infra-main/scaleway/backup.tf), `docs/secrets.md`

The bucket belongs to `infra-main`: `ashudev-homelab-backup-2`, region `fr-par`, endpoint
`s3.fr-par.scw.cloud`, versioning on, noncurrent versions expiring after 30 days, object lock off. It
lives in its own Scaleway project, so the IAM key the cluster holds cannot reach any other bucket.
How it is explained, and what a loss of the primary or the mirror would cost, is
[`how-it-works/backups.md`](../how-it-works/backups.md).

**Nothing here is automated.** The chart initialises no repository, on purpose: a job that could
create one could also create an empty one where a lost one used to be, and the next night would look
healthy. The four mirrors are created once by hand, with this page, and `backup-copy` fails until they
exist.

## What the laptop needs

`restic` and `rclone` at the versions the chart pins (`image.restic` and `image.rclone` in
`cluster/helm/backup/values.yaml`). The rest of the credentials come
from the vault: the primary's restic password (`homelab-backup-last-resort`), the OVH S3 pair
(`tofu output -raw access_key_id` and `-raw secret_access_key` in `infra-main/infra-main/ovh`), the
generated mirror password (`scaleway-homelab-backup`), and the Scaleway key pair for the backup writer
(the same note, the pair whose access key the `backup-restic` Secret holds — `docs/secrets.md`).

```bash
# The OVH side, read natively: restic's own S3 names for any store's pair.
export AWS_ACCESS_KEY_ID='<ovh access key>'
export AWS_SECRET_ACCESS_KEY='<ovh secret key>'

# The Scaleway side, through rclone: the remote `scw` exists only in the environment.
export RCLONE_CONFIG_SCW_TYPE=s3
export RCLONE_CONFIG_SCW_PROVIDER=Scaleway
export RCLONE_CONFIG_SCW_REGION=fr-par
export RCLONE_CONFIG_SCW_ENDPOINT=https://s3.fr-par.scw.cloud
export RCLONE_CONFIG_SCW_ACCESS_KEY_ID='<scaleway access key>'
export RCLONE_CONFIG_SCW_SECRET_ACCESS_KEY='<scaleway secret key>'
# The key writes objects and nothing else: rclone must not try to check or create the bucket.
export RCLONE_CONFIG_SCW_NO_CHECK_BUCKET=true

export MIRROR_BUCKET=ashudev-homelab-backup-2
export PRIMARY_BUCKET=ashudev-homelab-backup
export PRIMARY_ENDPOINT=s3.gra.io.cloud.ovh.net

# The two passwords, in files: `copy` reads the source's only from a file or a command.
printf %s '<primary restic password>' > /tmp/primary.pw && chmod 600 /tmp/primary.pw
export RESTIC_PASSWORD='<mirror restic password>'
```

`RESTIC_PASSWORD` is the **mirror's**, not the primary's: it is the destination for every command
below, and `--from-password-file` carries the other one.

## Create the four mirrors

One command per stream, run once. `--from-repo` with `--copy-chunker-params` gives the mirror the
primary's chunker parameters, so a file copied later deduplicates instead of arriving twice.

```bash
for s in nodes-nas nodes-nuc0 nodes-streaming nfs; do
  restic -r "rclone:scw:$MIRROR_BUCKET/$s" -o rclone.program=rclone \
    init --from-repo "s3:https://$PRIMARY_ENDPOINT/$PRIMARY_BUCKET/$s" \
    --from-password-file /tmp/primary.pw \
    --copy-chunker-params || echo "FAILED $s"
done
```

A stream that answers `repository already contains keys` is already created: nothing to do. A stream
the loop could not reach prints `FAILED <stream>`; fix it before going on.

## The first copy

The CronJob runs at 07:00 Paris time and copies only what is new, so the first night moves everything
the four repositories hold today (about 25 GB, well inside Scaleway's 75 GB free tier). To run it now
rather than wait:

```bash
kubectl -n backup create job --from=cronjob/backup-copy backup-copy-manual
kubectl -n backup logs -f job/backup-copy-manual
```

The log prints `copy <stream> ok` or `copy <stream> failed` per stream, and the job exits non-zero if
any stream failed — one stream that cannot copy never stops the other three.

## Prove it

The same snapshots on both sides, for every stream. `restic copy` re-encrypts, so a copied
snapshot has an **ID of its own** and records the source ID in `original` — comparing the two
`short_id` lists directly would always differ. Compare the primary's IDs with the mirror's
`original` field:

```bash
for s in nodes-nas nodes-nuc0 nodes-streaming nfs; do
  echo "== $s"
  restic -r "s3:https://$PRIMARY_ENDPOINT/$PRIMARY_BUCKET/$s" --no-cache snapshots \
    --json | jq -r '.[].short_id' | sort > /tmp/primary.$s
  restic -r "rclone:scw:$MIRROR_BUCKET/$s" -o rclone.program=rclone --no-cache snapshots \
    --json | jq -r '.[].original[:8]' | sort > /tmp/mirror.$s
  diff /tmp/primary.$s /tmp/mirror.$s && echo "identical: $(wc -l < /tmp/mirror.$s) snapshots"
done
```

The mirror also carries a snapshot whenever one is missing here: the mirror is pruned by the same
policy, so the two sets converge again at the next Sunday noon, and a stream that was pruned by hand
between the two dates shows the difference until the next copy.

Then the size, which must stay inside the primary's budget (`streams[].budgetGiB` in
`cluster/helm/backup/values.yaml` — the mirror is a copy, so it cannot be larger by much):

```bash
for s in nodes-nas nodes-nuc0 nodes-streaming nfs; do
  printf '%s ' "$s"
  restic -r "rclone:scw:$MIRROR_BUCKET/$s" -o rclone.program=rclone --no-cache \
    stats --mode raw-data --json | jq -r '.total_size'
done
```

The comparison is also the check that the destination is the intended bucket: rclone runs with
`NO_CHECK_BUCKET` on, because the key may only write objects and a check would make it try to create
the bucket. So a mistyped bucket name that happens to exist would accept the copy and look healthy —
the diff above is what catches it, and a missing mirror still fails the job.

### The versioning drill

Do this once, and log it below. Versioning is the undo for a mistaken delete and for a `restic forget`
on the mirror; a *noncurrent version* is what a replaced or deleted object leaves behind, and the
bucket's rule expires those after 30 days.

```bash
s=nodes-nas
# pick the newest snapshot object in the mirror and delete it
obj=$(rclone lsf "scw:$MIRROR_BUCKET/$s/snapshots/" --files-only | tail -1)
rclone deletefile "scw:$MIRROR_BUCKET/$s/snapshots/$obj"
RESTIC_PASSWORD="$MIRROR_PASSWORD" restic -r "rclone:scw:$MIRROR_BUCKET/$s" \
  -o rclone.program=rclone --no-cache snapshots          # one fewer
# the old version is still listed, timestamped `<name>-v<timestamp>-000`
rclone --s3-versions lsf "scw:$MIRROR_BUCKET/$s/snapshots/" | grep "^$obj-v"
# fetch it to a local directory, then put it back under its own name
ver=$(rclone --s3-versions lsf "scw:$MIRROR_BUCKET/$s/snapshots/" | grep "^$obj-v" | tail -1)
mkdir -p "/tmp/drill/$obj"
rclone --s3-versions copy "scw:$MIRROR_BUCKET/$s/snapshots/$ver" "/tmp/drill/$obj"
rclone copyto "/tmp/drill/$obj/$ver" "scw:$MIRROR_BUCKET/$s/snapshots/$obj"
RESTIC_PASSWORD="$MIRROR_PASSWORD" restic -r "rclone:scw:$MIRROR_BUCKET/$s" \
  -o rclone.program=rclone --no-cache snapshots          # back
```

**What defeats it:** deleting the Scaleway project or the bucket, losing the Scaleway account, or a
`restic forget --prune` on the mirror followed by more than 30 days of the objects' noncurrent
versions expiring. The mirror is the copy that survives an OVH loss, not a third provider.

| Date | Stream | Snapshot object deleted | Restored | Verified by |
|---|---|---|---|---|
| 2026-12-09 | `nodes-nas` | `de570b4e36cf…` (newest) | yes, from its noncurrent version | `restic snapshots` 18 → 17 → 18; `rclone --s3-versions lsf` listed the object as `…-v2026-12-09-231339-000` while deleted |

## Restoring from the mirror

When the OVH side is unreachable and the file or the claim is needed now, restic reads the mirror the
same way. The repository layout — one repository per stream, the same snapshot IDs — is what lets a
restore procedure point at `rclone:scw:…` instead of `s3:…`:

```bash
restic -r "rclone:scw:$MIRROR_BUCKET/nodes-nas" -o rclone.program=rclone \
  restore latest --target /tmp/restore
```

Steps 1–3 of [`restore.md`](restore.md) then work unchanged; only the address of the repository
changes, and the mirror's password replaces the primary's.
