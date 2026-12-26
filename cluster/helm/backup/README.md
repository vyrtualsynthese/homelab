# `backup`

Nightly copies of everything on the cluster that a rebuild cannot reconstruct, into one OVH Object
Storage bucket, and a nightly `restic copy` of the four cluster repositories into a second bucket at
Scaleway (`fr-par`). Six restic repositories, one per stream: `nodes-nas`, `nodes-nuc0`,
`nodes-streaming`, `nfs` and the two edge streams `edge-rbp0` and `edge-rbp1`. The second copy covers
the four the cluster writes; the two edge repositories are their hosts' to copy.

## The contract

1. **`values.yaml` is the coverage matrix.** A claim is backed up because a row names it, and for no
   other reason. Adding a stateful application means adding its row in the same change, with the
   measured size beside it. A row whose claim directory cannot be resolved on its node **fails that
   node's job** — silently backing up less than the matrix says is the failure this chart exists to
   prevent. The one tolerated shape is a `sqlite` row whose claim exists but holds no database yet:
   an application installed and never started prints `row-warning` and the job carries on, with the
   claim still backed up whole. A database that is present and cannot be staged is the opposite and
   still fails the job, because that is data going unbacked. Decided 2026-11-22 for Plex and Kavita,
   after the `first-streaming` job of 2026-11-20 failed on exactly those two shapes. The `nfs` stream
   tolerates a third, as a warning: `restic` exit 3 means the snapshot was saved and a source could
   not be read, and on those exports that is a permission the job cannot fix — every one carries
   `root_squash`, so the server checks each read with the export's anonuid and a file owned by
   another uid is unreadable whatever capabilities the container holds — with the Syncthing export a
   live folder besides. The job prints `unreadable path=<tag>` and backs up the rest; every other
   non-zero exit still fails the night.
2. **No job initialises a repository.** `restic init` is run once by hand, four times, and never by a
   CronJob: a job that could create a repository could also create an empty one where a lost one used
   to be, and the next night's backup would look healthy. The four mirrors are the same: each is
   created once with `restic init --from-repo … --copy-chunker-params`, from
   [`docs/runbooks/backup-mirror.md`](../../../docs/runbooks/backup-mirror.md), so copied snapshots
   deduplicate in the destination. A stream whose mirror was never created fails `backup-copy` — the
   one failure that is meant to be red until the operator runs that page.
3. **Every read is mounted read-only.** The jobs read the `local-path` roots and the NFS exports
   directly, because the claims live in eleven namespaces and a claim mount would need eleven pods.
   Nothing writes into a claim; the only writable volume is the staging `emptyDir`.
4. **Databases are copied, not read.** A `kind: sqlite` row stages each database through SQLite's
   backup API, which is consistent while the application is writing. Restic then reads the staged copy
   and skips the live file, including its `-wal`, `-shm` and `-journal` siblings. The staged copy is
   the one a restore uses. The verifier fails any `sqlite` row whose stream snapshot holds no staged
   database, so a `db:` pattern that went stale loses the copy for one night, not forever.
   A `kind: files` row may also declare `mustMatch`, and then the verifier fails the run when the
   stream's newest snapshot holds no file matching it under that claim. It is for a directory whose
   producer can stop while the directory stays: `postgres-dumps` declares `["*.dump"]`, because a
   stopped dump CronJob leaves every stream green on a claim that holds nothing. A stream marked
   `external` is the same check one level up: its writer is a host outside the cluster (an edge Pi
   running `ansible/pi/hosts-pi.sh stream`), so the chart reads and verifies it and never prunes it —
   the host's own timer does. Its `mustMatch` paths are the lower bound, checked against the newest
   snapshot of that stream.
5. **A row's `exclude` means "not backed up".** It is applied to the claim copy *and* to staging, so an
   excluded database is not quietly staged back in. It is reserved for what is large and rebuilt from
   something else: poster art, logs, caches, an application's own rotating database copies. An entry
   without a slash is a name and excludes that name at any depth; an entry with a slash is relative to
   the claim's root. Until 2026-11-22 every entry was anchored at the root, which matched nothing for
   Plex and carried 6.73 GiB of its art in the stream; `files/prepare.py` and the top of `values.yaml`
   state the rule, and `hack/tests/test_backup_prepare.py` holds both shapes. An entry that matches
   nothing in the claim is now named: the node job prints `exclude-unused row=<namespace>/<claim>
   pattern=<entry>` while the claim is mounted, and `backup-verify` repeats it at 08:30 from the report
   the job leaves in the snapshot, because the verifier reads snapshots and never a claim. It is a
   **warning, not a failure** — an application that has not written its `cache/` yet matches nothing
   either, and an exclusion that matches nothing costs space rather than data, which `budgetGiB` is
   what bounds. The `nfs` stream has no prepare step, so `backup-nfs.sh` counts its own words before
   each export's restic call — same reading, a bare name at any depth or a path from the export's
   root — and prints `exclude-unused path=<tag> pattern=<entry>` for one that matches nothing. That
   line lives in the job's log and nowhere else, and `backup-verify` does not repeat it: the verifier
   reads snapshots, and the only tree this job can write is the export itself, which is mounted
   read-only and is what the backup is made of, so a report the verifier could see would have to be
   written into the thing being backed up. The morning check is therefore the log of the previous
   night's job, `kubectl -n backup logs job/<name>`, or the same lines in Loki with
   `{namespace="backup"} |= "exclude-unused"` — and `|= "unreadable"` finds the export whose restic
   run saved a snapshot with a source it could not read.
6. **`pv:` pins a row that would otherwise be ambiguous.** The local-path provisioner names a directory
   `<pvName>_<namespace>_<claimName>`, and a deleted claim leaves its directory behind. Two rows today
   match two directories for that reason (`pgadmin-config`, `calibre-web-automated-config`); the pin
   is what lets the job be exact instead of lucky.
7. **A node may name a snapshot hook, and the hook is fail-closed.** `nodes.streaming.rcon` is the
   Minecraft server: before staging and restic the job sends `save-off` then `save-all flush`, holds
   saving off across both, and sends `save-on` in a `finally` block even when preparation or restic
   fails. The server pod never runs the backup. The job reads `password` from Secret
   `backup-minecraft-rcon` in the `backup` namespace (Secrets do not cross namespaces; it holds the
   same value as `minecraft/minecraft-rcon`) and reaches the RCON Service directly on port `25575`,
   never through the router. If the job pod is killed mid-snapshot, saving stays off: the recovery is
   `python3 hack/minecraft_ops.py rcon "save-on"` (with the admin RCON port-forward running).
   The hook's failure paths are tested in
   `hack/tests/test_backup_rcon.py`; `python3 cluster/helm/backup/files/rcon_hook.py --dry-run pre`
   prints the two pre commands without connecting.

## What each job does

| Objects | Runs | Reads |
|---|---|---|
| `backup-node-nas`, `backup-node-nuc0`, `backup-node-streaming` | 04:30, 05:00, 05:30 Europe/Paris | the node's `local-path` roots and its host configuration |
| `backup-nfs` | 06:00 | the `nas` exports: syncthing, koillection uploads and the ACME store — and its own `exclude` words, naming the ones that match nothing |
| `backup-copy` | 07:00 | each of the four cluster repositories, copied to its mirror at Scaleway: `restic copy` reads the OVH one natively and writes through rclone, because one restic process cannot hold two S3 accounts |
| `backup-prune` | Sunday 12:00 | every repository, each with its own policy: `forget --keep-daily 7 --keep-weekly 4 --keep-monthly 12`, and on the `nfs` stream `--keep-monthly 24 --keep-yearly 10`. Each cluster stream's mirror is pruned in the same pass with the same flags: `restic copy` never removes a snapshot, so without that second `forget` the mirror would keep every one ever taken |
| `backup-verify` | 08:30 | every repository: newest snapshot age, size against budget, each `sqlite` row's staged database, each `mustMatch` row's files, each control-plane server's own etcd upload, and each node row's `exclude` entries that matched nothing |

Each node job is one Python container plus an init container that copies the pinned `restic` binary
out of its image into an emptyDir. `backup-node.py` owns the sequence: optional RCON guard, then
`prepare.py` (stages the databases and writes the two path lists), then one restic run, then
`rcon_hook.py`'s `save-on` in a `finally` block. The copy job uses the same copied-binary pattern for
rclone. The prune and verify jobs own no data; they are here so the retention policy and the health
check live beside what they check.

`backup-verify` is the only job with a service account and a token. The etcd snapshots are not in
restic any more: each control-plane server uploads them to the bucket's `etcd/` prefix itself, and
K3s's reconcile publishes one `ETCDSnapshotFile` per object, naming the server that took it. The
verifier reads those objects, and the nodes they belong to, through the API — the two read rules are
in `templates/rbac-verify.yaml` and nothing else is granted. Every other job carries
`automountServiceAccountToken: false` because a backup job reads files and writes restic.

## Facts proven against the cluster

- A WAL database on a **read-only** mount opens with `mode=ro` and `backup()` produces an
  `integrity_check`-clean copy. Verified 2026-11-20 on `sonarr.db` through a temporary pod.
- `--host "$NODE"` is not optional: without it restic names each snapshot after the pod, finds no
  parent snapshot, and rescans the whole stream every night instead of only what changed.
- Restored databases are the **staged** copies under `/staging/claims/<namespace>/<claim>/`, never the
  live file in the claim.
- The `nfs` exclusion check reads the live exports as matching on 2026-11-23: `.stversions` under four
  Syncthing folders (55 MB of them inside `Scans`), and `logs`, `log`, `geoip`, `ui.prev`, `.cache` and
  `.npm` at the root of the qBittorrent config export. Read through the two applications' own pods,
  read-only, so the first night after the check landed prints no `exclude-unused` line for the four
  exports in scope.

## Sizes

Measured 2026-11-20: 12.2 GB in scope. The books library was dropped from scope by the operator on
2026-11-20, which is why this is not the 34.1 GB the first measurement found. The per-row numbers and their
exclusions are in the design,
[`docs/superpowers/specs/2026-11-20-backups-design.md`](../../../docs/superpowers/specs/2026-11-20-backups-design.md),
and the budget each stream is allowed is `streams[].budgetGiB` in `values.yaml`.

That 12.2 GB was a design figure, not a repository measurement. Measured from the bucket on
2026-11-22, `nodes-streaming`'s nightly snapshot held 10.04 GB, of which 6.73 GiB was Plex's claim
with its exclusions matching nothing; after that fix a snapshot reads 2.56 GiB. The three snapshots
taken before the fix were then forgotten by hand, and `restic stats --mode raw-data` read 650.8 MiB
over the four that remained. The live repository is the number the budget bounds, and 12 GiB is that
measurement plus the churn of the retained tail, including the Minecraft row added on 2026-12-17.
The living page is
[`docs/how-it-works/backups.md`](../../../docs/how-it-works/backups.md).

## Operating it

- The restore procedure and its drill log: `docs/runbooks/restore.md` (written by the same work stream,
  before the first off-box snapshot is trusted).
- The second copy: `docs/runbooks/backup-mirror.md` — creating the four mirrors once, the first copy,
  and the versioning drill. The page that explains it is `docs/how-it-works/backups.md`.
- The credentials: [`docs/secrets.md`](../../../docs/secrets.md).
- A failed job's log names the row that failed; fix the row, not the job. `kubectl -n backup get
  cronjob` and `kubectl -n backup logs job/<name>` are the two commands that answer most questions.
- If `backup-node-streaming` fails after `save-off` (including a pod killed mid-snapshot), check the
  server's saving state and turn it back on from an admin session with the RCON port-forward
  running (`kubectl -n minecraft port-forward svc/minecraft-server-rcon 25575:25575`):
  `python3 hack/minecraft_ops.py rcon "save-on"`. The job
  itself always tries `save-on` on a normal failure; the manual command covers a hard kill, and the
  reply must say saving is enabled before the next night is considered healthy.
