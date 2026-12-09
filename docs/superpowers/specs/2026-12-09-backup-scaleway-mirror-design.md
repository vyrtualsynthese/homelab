# A second copy of the backup at Scaleway, in Paris

Date: 2026-12-09. Status: approved by the operator (approach and access) on 2026-12-09; the card is
[#402](https://vikunja.kub.internal/tasks/536).

> **In one line.** Four nightly `restic copy` runs write the four cluster repositories into a second
> S3 bucket at Scaleway, `fr-par`, so losing the OVH account, one bucket or one region no longer
> loses every copy.

## Why

Today every repository lives in one OVH bucket in `GRA`. A revoked key, a deleted bucket or an OVH
account problem is a single event that takes the primary and the copy together. The five restic
repositories already survive a disk; this makes the estate survive a provider.

Scaleway SAS (France) Object Storage was chosen by the operator's EU-only decision
([2026-11-21](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-21-sovereign-eu-providers-only.md)): `fr-par` (Paris),
S3-compatible, 75 GB storage and 75 GB egress free per month, versioning and object lock available.
At the size measured on the card (~25 GB) the copy is inside the free tier.

The bucket is card #534's, merged in `infra-main`: `ashudev-homelab-backup-2`, `fr-par`, endpoint
`s3.fr-par.scw.cloud`, in its own Scaleway project, versioning on, noncurrent versions expire after
30 days, object lock off.

## Approaches

1. **`restic copy` with both repositories as native S3.** Not possible: restic holds one backend
   configuration per process, so the source and destination share the `AWS_*` key pair. Its own
   documentation says so and points at rclone.
2. **`restic copy` with one side through rclone** (chosen). rclone is configured as two remotes from
   environment variables, one per provider, and restic copies from the native S3 primary to a
   `rclone:scw:` destination. `copy` re-encrypts under the destination's own key, so the two
   repositories have different passwords.
3. **`rclone sync` the source bucket to the destination bucket.** Copies the repository 1:1, so both
   share one key and password (a stolen OVH key opens the copy) and no re-encryption happens.
   Rejected on the card's own requirement.
4. **An intermediate local repository.** Doubles disk and wall time for the same result. Rejected.

## Decisions the card asked to settle

- **Object lock: off. Versioning alone.** Scaleway cannot enable object lock after creation, and the
  Terraform says so. A mistaken delete leaves a delete marker, and a `restic forget` on the mirror
  deletes versions that expire after 30 days: that month is the undo window for an accidental prune,
  not restic retention. What defeats it: deleting the project or the bucket, or losing the Scaleway
  account.
- **The key is per project, not per bucket.** The Scaleway IAM application lives in the backup
  project, whose only bucket is `ashudev-homelab-backup-2`, so its blast radius is that one bucket's
  objects and configuration. The OVH key stays scoped to its own bucket.
- **Destination pruning.** `restic copy` never removes a snapshot, so the mirror runs `restic forget`
  with the same retention as the primary, from the same weekly job, after the primary's own prune.
  Without it the mirror would keep every snapshot ever taken.
- **Egress.** OVH egress is free, so the nightly read costs nothing; Scaleway ingress is free, and a
  restore fits in the 75 GB monthly egress allowance.
- **The two edge repositories are out of scope.** They are written by the Pis from
  `/etc/restic/edge.env`, which the cluster does not hold; copying them means either giving the
  cluster that file or running the copy on each Pi. A follow-up card.

## What gets built

- `values.yaml`: a `mirror:` block (bucket, endpoint, region, secret name) and `image.rclone`, so the
  copy job's image is pinned like every other one. A helper renders the mirror URL of a stream.
- One `backup-copy` CronJob at 07:00, after the four nightly backups (04:30–06:00) and before
  `backup-verify` (08:30), pinned to `nas` like the prune job. It runs `files/copy.sh`, rendered from
  the same `streams:` list so a new cluster stream is copied without a second edit, and skips
  `external` ones.
- An init container from `rclone/rclone` copies the binary into an emptyDir; the restic container
  prepends it to `PATH`. Both repositories share nothing but the script.
- A separate Secret `backup-mirror` holds `MIRROR_PASSWORD` and the Scaleway pair
  (`SCW_ACCESS_KEY_ID`, `SCW_SECRET_ACCESS_KEY`), read by the copy and prune jobs alone:
  `backup-restic` is `envFrom` on every job on every node, and a key that writes the mirror does
  not belong in the containers that read application data. The copy job takes `RESTIC_PASSWORD`
  from `MIRROR_PASSWORD` and reads the primary's from the Secret mounted as
  `/secrets/primary/password`, passed as `--from-password-file` (restic 0.19 reads no
  `RESTIC_FROM_PASSWORD` for `copy`); the `AWS_*` stay the OVH pair for the native source.
  Created by hand from the password manager; the chart initialises nothing.
- `prune.sh` gains the mirror half: same retention flags, destination through rclone.
- One-time repository creation: `restic init --from-repo <ovh> --copy-chunker-params` per cluster
  stream, so copied snapshots deduplicate in the destination. A runbook, run once by the operator.
- Documentation: `docs/how-it-works/backups.md` (the second copy, its cost, what defeats it),
  `docs/runbooks/restore.md` (reading the mirror), `docs/secrets.md` (the new keys), and the init
  runbook.

## Verification

- `restic snapshots` on each mirror lists the same snapshots as its OVH repository — not the same
  IDs, since `restic copy` re-encrypts, but each mirror snapshot's `original` field is the primary's
  snapshot ID.
- `restic stats --mode raw-data` on the mirror is within the primary's budget; the verifier's
  `budgetGiB` check still passes on the primary.
- With versioning on, deleting an object by hand leaves a delete marker and the object comes back;
  the command and its output go in the runbook's drill log.
