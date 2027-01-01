# Backups

> **In one line.** Every night, `restic` streams (restic is the backup program: it stores encrypted,
> deduplicated snapshots — one point-in-time copy each — in repositories inside one OVH bucket) carry
> the data a rebuild cannot recreate: application configuration, the PostgreSQL dumps and their
> roles, syncthing and koillection's uploads, and the two edge Pis' own state. The cluster's own
> database sits in the same bucket, uploaded by K3s itself.
>
> **Use it when** you are adding a stateful application, a job went red, a stream looks stale, or you
> are weighing what a loss would cost · **Verified** 2026-12-15: the second copy and its alert read
> back from the live cluster; on 2026-11-22 a claim was rebuilt from its snapshot and the application
> ran from it, and a production etcd snapshot restored into a throwaway cluster · **Kind:** explanation
>
> **Sources** `cluster/helm/backup/values.yaml` — the matrix, one row per claim —
> `cluster/helm/backup/files/verify.py`, `cluster/helm/backup/files/prepare.py`,
> `cluster/helm/databases/postgres/templates/configmap-dump-script.yaml`

The design is [`superpowers/specs/2026-11-20-backups-design.md`](../superpowers/specs/2026-11-20-backups-design.md);
the code is [`cluster/helm/backup/`](../../cluster/helm/backup/README.md); the restore procedure and
its drill log are [`runbooks/restore.md`](../runbooks/restore.md). When the cluster itself is gone, the
page is [`runbooks/last-resort.md`](../runbooks/last-resort.md): a laptop, the vault and the bucket,
with no `kubectl` at all.

## One bucket, one repository per stream

One OVH Object Storage bucket in `GRA`, 1-AZ Standard class, €7.10 per TB-month. Each stream is its
own restic repository inside it, so a broken stream cannot damage another's history.

| Repository | Written by | Runs (Europe/Paris) | Holds |
|---|---|---|---|
| `nodes-nas` | `backup-node-nas` | 04:30 | the PostgreSQL dumps and their `globals.sql`, Grafana's database, CrowdSec's decision database and its configuration |
| `nodes-nuc0` | `backup-node-nuc0` | 05:00 | eleven claims from ten applications, the node's `/etc` |
| `nodes-streaming` | `backup-node-streaming` | 05:30 | the media stack's configuration, Minecraft's world and plugin databases, and the node's `/etc` |
| `nfs` | `backup-nfs` | 06:00 | syncthing, koillection's uploads, the ACME store |
| `edge-rbp0` | `hosts-pi.sh stream` on `rbp0` | 04:30 | Pi-hole's `gravity.db` and its blocklist config, wg-easy's database (panel account and peers), the host's boot files |
| `edge-rbp1` | the same on `rbp1` | 04:30 | the same |

The two edge rows are the hosts' own timers. The unit pins `Europe/Paris` in the calendar, so they
fire at the same instant as the cluster rows: `rbp0`'s clock is `Europe/Paris` and `rbp1`'s is
`Etc/UTC`, and the zone in the unit is what keeps that from mattering. A 15-minute random delay
spreads the timer's start. The Pis are described below.

The syncthing application's own chart carried a restic CronJob until 2026-11-20. It pointed at an
AWS bucket that never existed, so it had never written a snapshot; the `nfs` row above is what
covers that folder now.

`backup-prune` runs Sunday at noon and keeps one snapshot a day for a week, one a week for a month,
one a month for a year. It skips the two `edge-*` streams, which each host prunes itself at 05:30
on Sunday with the same 7/4/12 tail. The `nfs` repository reaches further, because it is the one holding data no
source can re-supply: two years of monthly snapshots and ten years of yearly ones. `backup-verify`
runs at 08:30 and is the one that says whether a stream is still advancing.

### How far back an undo reaches

| The snapshot you get | `nodes-nas`, `nodes-nuc0`, `nodes-streaming` | `nfs` |
|---|---|---|
| the last week | nightly | nightly |
| the last month | weekly | weekly |
| the last year | monthly | monthly |
| the last two years | gone | monthly |
| years three to ten | gone | yearly |
| older than ten years | gone | gone |

The horizon is the operator's decision of 2026-11-22, recorded in
[`cluster/helm/backup/values.yaml`](../../cluster/helm/backup/values.yaml) as `retention:` on the
`nfs` stream. A mistake found within a week has a nightly snapshot on every stream, and one found a
few months later has a monthly; on `nfs`, a photo deleted nine years ago is still in a yearly
snapshot.

## The second copy, at Scaleway

Everything above lives in one OVH bucket in one region. That is one account, one key and one
provider: a revoked key, a deleted bucket or an OVH incident would take the primary and every copy
with it. So the four cluster repositories are copied every night at 07:00 into a second bucket at
**Scaleway**, in Paris (`ashudev-homelab-backup-2`, `fr-par`, endpoint `s3.fr-par.scw.cloud`), by
`backup-copy`. Scaleway is a French company with its data in the EU, the constraint the operator set
on 2026-11-21 in the [provider decision](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-21-sovereign-eu-providers-only.md).

The copy goes through **rclone**, a file-transfer tool that speaks S3 to both providers: one restic
process cannot hold two S3 accounts at once, so the primary is read as S3 and the mirror is written
through rclone. `restic copy` re-encrypts as it writes, so the mirror has its **own password** — a
stolen OVH key does not open the copy, and the mirror's key does not open the primary.

What it costs: 75 GB of storage and 75 GB of egress free per month; the filled mirror measured
**9.46 GiB in 730 objects** on 2026-12-10, so today it is inside the free tier. Above it,
€0.00803/GB-month for One Zone or €0.01606/GB-month Multi-AZ, and the bucket is Multi-AZ, which
removes one availability zone from the failure list. What it would cost at the ceiling: the four
repositories' budgets in `values.yaml` add up to 58 GiB, so even an estate at every ceiling stays
under €0.94/month. The dashboard's cost panel carries that share beside the OVH bill, computed from
the same repository bytes the verifier reports.

The copy is watched as a copy, not as four streams. `BackupCopyStale` fires when `backup-copy` has not
succeeded in 26 hours, and the `Second copy · age since last success` panel on
[`Homelab · Backups`](../reference/dashboards.md) shows the number the rule reads. Both take the
CronJob's own last-success timestamp: the job copies all four cluster streams or fails, and nothing in
the cluster holds the mirror's credentials to list its snapshots. That is the deliberate difference
from every other backup rule — a missing series here is the failure the rule exists for, so its
`noDataState` is `Alerting`, where the primary's rules treat silence as healthy.

The undo window: the bucket keeps **versioning**, and a replaced or pruned object's older version
stays for 30 days. Object lock is off — it cannot be enabled after the bucket exists, and a locked
object cannot be deleted, which `restic prune` has to do. So the window for an accidental delete or a
`restic prune` on the mirror is one month, and there is no permanent write-once protection. What
defeats the copy entirely: deleting the Scaleway project or bucket, or losing the Scaleway account.

`restic copy` never deletes, so each stream's mirror is pruned in the same weekly pass as its
primary, with the same retention flags; without that, the mirror would keep every snapshot ever
taken. Nothing initialises a mirror automatically: the four repositories are created once from
[`runbooks/backup-mirror.md`](../runbooks/backup-mirror.md), and a stream whose mirror is missing
fails the copy job on purpose.

The two edge Pis' repositories (`edge-rbp0`, `edge-rbp1`) are **not** in the second copy: their
credential is a file on the host (`/etc/restic/edge.env`), which the cluster does not hold. A
follow-up card carries that decision.

## The coverage matrix is `values.yaml`

A claim is backed up because a row in
[`cluster/helm/backup/values.yaml`](../../cluster/helm/backup/values.yaml) names it, and for no other
reason. That file is therefore the list to edit when an application with a claim is added or removed,
in the same change as the application.

| Row kind | What the job does |
|---|---|
| `sqlite` | copies each database through SQLite's backup API into the staging volume, then hands restic the staged copy and the claim *without* its live database files |
| `files` | hands restic the claim directory as it is |

A row may carry an `exclude` list, and that list is the statement of what is not backed up: poster
art, caches, an application's own rotating copies. It is reserved for what is large and rebuilt from
something else. A row may also carry `pv:` when two directories on the disk match the same claim name
— a deleted claim leaves its directory behind, and the job refuses to guess.

Four live claims are deliberately left without a row. Each is a decision, not a gap, and the reason
is written here because a claim nobody backs up is the one thing this page must never leave implicit:

| Claim | Node | Why it is not backed up |
|---|---|---|
| `docs-site-site` | `nuc0` | the site is rebuilt from every repository's `docs/` folder every minute by its own CronJob; the claim holds only the published tree and the builder's state file (repository names, shas, build errors), all of it rewritten by the next build, so a restore buys nothing |
| `postgres-data` | `nas` | a running database's directory is not a consistent copy; the dumps on `postgres-dumps` are the restore path |
| `prometheus-server`, `storage-loki-0` | `nas` | the Loki and Prometheus exclusion in [What is deliberately not backed up](#what-is-deliberately-not-backed-up) below |

Alongside the claims, the two control-plane jobs copy `/host/etc/rancher/k3s`, `/host/etc/exports`,
`/host/etc/netplan` and a short list of systemd units. That is not a rebuild; it stops the files a
rebuild needs from vanishing with the disk.

## The etcd snapshots, which restic does not carry

The cluster's own database is a fifth prefix in the bucket, `etcd/`, and not a repository inside it.
Each control-plane server uploads its own snapshot there every six hours, named
`etcd-snapshot-<server>-<unix seconds>.zip`; three servers at four a day keeps the newest 180
objects, about fifteen days. The access key is not on the nodes: it lives in the Secret
`kube-system/k3s-etcd-snapshot-s3-config` (type `etcd.k3s.cattle.io/s3-config-secret`), which K3s
reads on every snapshot, and `/etc/rancher/k3s/config.yaml` names it along with the bucket, the
`etcd/` prefix and the retention.

Those uploads are the live record of `nuc0`, `streaming` and `rbp2`, and the one piece of the
cluster a rebuild cannot re-derive from git: every Secret, every claim object, the ArgoCD
Applications and the PVCs come back with them. [`runbooks/restore-etcd.md`](../runbooks/restore-etcd.md)
is the procedure and the drill log.

From 2026-11-20 to 2026-11-25 the two control-plane jobs also copied the snapshot directory into
their restic streams, as the bridge until this upload landed. Those copies are still inside the
snapshots the monthly tail keeps, and are still restorable; no night adds one any more, and
`backup-verify` reads the uploads rather than the copies.

## The two edge Pis

The Pis are the one part of the fleet that backs itself up. A Pi that waits for the cluster to pull
its state is not backed up when the cluster is what is being rebuilt, so each host runs its own
timer and writes its own repository — `edge-rbp0` and `edge-rbp1` in the same bucket — with
`ansible/pi/hosts-pi.sh stream`. The cluster only reads them: `backup-verify` fails a stream whose
newest snapshot is over 26 hours old, over its 1 GiB budget, or missing either database named below.
It never prunes them; each host prunes its own at 05:30 on Sunday with the chart's 7/4/12 retention,
so two `forget` runs never race over the lock.

The nightly run is at 04:30 `Europe/Paris` on both hosts. It stages the stack under
`/var/lib/pi-backup/tree`, copies every SQLite database through SQLite's own backup API — a live
`gravity.db` keeps its committed rows in the `-wal` file beside it, so a byte copy is not a backup —
and hands the tree to restic `0.19.1`. That version is installed as a checksum-verified static
release because the two images carry 0.16.4 and 0.12.1, and one repository wants one writer.

Three paths are left out on purpose, measured on `rbp0` on 2026-11-26:

| Left out | Size | What losing it costs |
|---|---|---|
| `pihole-FTL.db*` | 385 MB | the query log, which is a log; Pi-hole starts a fresh one |
| `etc-pihole/listsCache/` | 26 MB | blocklist downloads that `pihole -g` fetches again |
| `gravity_old.db` | 57 MB | nothing: the updater's copy of the database the same snapshot holds |

What remains is about 60 MB per host: 56 MB of `gravity.db` and 97 KB of wg-easy's own database.
`hosts-pi.sh backup` — the manual copy taken before a reflash — keeps all three, because a USB stick
has room and a reflash does not need a second reason to fail.

**The stream reports on itself.** Since 2026-11-29 each host writes the unit's own state — the last
run, its exit code, the last success, and whether the timer is armed — as `pi_backup_*` in the
textfile directory its node-exporter serves, and a failed run pushes its journal to Loki under
`{job="pi-diagnostics", host=...}`. The `EdgeBackupBroken` rule turns that into a card naming the host
on the night the run fails, rather than waiting for `backup-verify` to notice the snapshot is stale at
08:30. The install, the series and the incident ladder are in
[the edge backup runbook](../runbooks/pi-backup.md).

Both hosts also ran a root cron at 04:00 until 2026-11-26, calling
`/home/vronteix/scripts/backup.sh` against an AWS bucket whose keys had been revoked: every night
printed an authentication error and saved nothing. `setup` retires that cron line and the dead
`RESTIC_*`/`AWS_*` keys in `/etc/environment`. Its `docker system prune -af` is not replaced, since
the nightly stream does not need the disk back.

## What is deliberately not backed up

| Not backed up | Why |
|---|---|
| music, the media library, the stash library, downloads | by the operator's decision: bulk data that a source can re-supply, and far larger than the rest combined |
| the books library (22 GB on `nas`) | by the operator's decision on 2026-11-20: re-acquiring a book is possible, and it was the single largest thing in scope — dropping it took the bill from €0.24 to €0.09 for the first snapshot |
| Loki logs, Prometheus metrics | reconstructed by what writes them; the history is not worth €7.10 per TB here |
| poster art, thumbnails, caches, application log directories | rebuilt from the metadata providers on the next refresh |

## What the numbers are

Measured on 2026-11-20, after every exclusion: **12.2 GB** in scope. The first measurement was
34.1 GB; the books library left scope the same day.

| Stream | On disk | After exclusions |
|---|---|---|
| `nodes-streaming` | 12.9 GB | 3.7 GB |
| `nodes-nuc0` | 0.94 GB | 0.25 GB |
| `nodes-nas` | 3.10 GB | 0.10 GB |
| `nfs` | ≈ 3 087 GB | 6.9 GB |

The etcd snapshots left the streams on 2026-11-25. The 1.11 GB row they used to add is what the
older `nodes-nuc0` and `nodes-streaming` snapshots still hold, one copy per retained snapshot; no
night adds a new one, and the uploads themselves are 6–7 MB each per server.

Those are the design's numbers. The repository disagreed with the first row from its first night,
and the reason was a defect rather than a larger library: on 2026-11-22 the `nodes-streaming`
snapshot held **10.04 GB**, of which 6.73 GiB was Plex's claim. Every exclusion in that row named
a directory Plex keeps three levels down, under `Library/Application Support/Plex Media Server/`,
and the job anchored each entry at the claim's root, so none of them matched — poster art, the
transcoder cache, the thumbnails and Plex's own eight dated database copies had been carried
since 2026-11-20. The row and the job were fixed that evening. The next run read **2.56 GiB**:
2.05 GiB of staged databases, 0.51 GiB of etcd copies, a few megabytes of configuration, and 785
files instead of 46 500. An exclusion without a slash is now a name at any depth, and one with a
slash is relative to the claim's root.

The three snapshots taken before the fix were then forgotten by hand, and that was a choice rather
than a necessity: `keep-daily 7` drops them once they are eight days old, so the prune of
2026-11-29 would have freed the art on its own — the monthly tail keeps the newest snapshot of
November, which is a post-fix one, not an old one. What the hand forget bought was the measurement
and the budget below, a week early, at the cost of the restore points for 2026-11-21 and the
morning of 2026-11-22. A snapshot of the same evening was read first, and its staged Sonarr
database restored with `pragma integrity_check` → `ok`.

One gap is worth naming, because the tail cannot close it: `forget` groups snapshots by host and
paths, and the `etcd-pre131-streaming` copy left from the 1.31 move carries a host of its own, so it
is a group of one and no `keep-*` rule will ever remove it. It costs almost nothing — it holds the
same streaming snapshot directory the nightly already carries — and dropping it is a by-hand decision,
not a scheduled one. Two companions tagged `etcd-pre131-{rbp2,nas}` held that same directory and were
forgotten by hand on 2026-11-22, once the 1.31 run's file names were read: they were one server's
state under two other node names.

The first snapshot costs about €0.09; with the shared tail the three rebuildable repositories settle
between 15 and 25 GB, roughly €0.11–0.18 a month. The `nfs` repository is 3.6 GB today and grows only
as the photos and documents change. Egress is free, so a restore costs nothing but time.

`budgetGiB` in `values.yaml` is the same number as a ceiling: the verifier fails a stream whose
repository passes it. The four budgets sum to 58 GiB, well above the top of the expected range: the
`nodes-streaming` ceiling carries the nightly Minecraft row added on 2026-12-17 (the verifier read
9.2 GiB over 26 snapshots on 2026-12-26) and a separate etcd copy per retained snapshot that the
older snapshots still hold, and the `nfs` one holds ten years of yearly versions of the photos and
documents. So a stream that picks up a directory it should not have still trips the check long
before the bill notices. Past its budget, raise the number deliberately; a stream hundreds of
gigabytes over it is a directory that should not be in a row.

## Pausing Minecraft saves around the snapshot

The Minecraft server keeps world region files and plugin SQLite databases open while it runs, so a
blind copy of its claim can catch a half-written world. The backup job on `streaming` pauses
automatic saving around the snapshot instead of stopping the server: it sends `save-off`, then
`save-all flush` over RCON, stages the SQLite copies inside that window, runs restic with saving
still off, and always sends `save-on` in a `finally` block, including when preparation or restic
fails. The server pod is never the backup runner; the job reaches the cluster-only RCON Service
directly on port `25575`, which is never routed from the internet. Stopping the server was
rejected because it would take the world offline every night for the backup.

The job reads its password from the `backup` namespace's Secret `backup-minecraft-rcon`, which holds
the same `password` value as `minecraft/minecraft-rcon`; Secrets do not cross namespaces. If the
job is killed mid-snapshot before its `finally` runs, saving stays off until the operator turns it
back on from an admin session (with `kubectl -n minecraft port-forward svc/minecraft-server-rcon
25575:25575` running) with `python3 hack/minecraft_ops.py rcon "save-on"` and confirms the reply
says saving is enabled. A failed `save-off` or flush stops the job before restic reads the claim, so no
inconsistent snapshot is written as a success. The hook's happy and failure paths are covered by
`hack/tests/test_backup_rcon.py`, and `python3 cluster/helm/backup/files/rcon_hook.py --dry-run pre`
prints the two pre-snapshot commands without connecting.

The `minecraft-server-data` row was added on 2026-12-17 (card #422) after the first beta boot bound
the claim: 460.1 MB on disk, with the five live plugin SQLite databases (`teams.db`, GrimAC's
`history.v1.db`, MailboxGUI's `data.db`, WorldGuard's `profiles.sqlite` and `prism.db`) staged
through SQLite's backup API. The first snapshot with that row, `cbe6498c` on 2026-12-17 15:01Z, was
taken with the RCON guard above; the same day it was restored into a scratch claim, booted, and
recorded in the drill log of [`restore.md`](../runbooks/restore.md).

## The five ways it fails

1. **A row resolves to nothing.** The claim was renamed, deleted, or moved to another node. That
   node's job fails and `JobFailed` fires; the fix is the row, not the job. The job never silently
   backs up less than the matrix says.

   One shape is deliberately not a failure: a `sqlite` row whose claim exists but holds no database
   yet, which is an application installed and never started. The job prints `row-warning` for that
   row and backs the claim up whole, so a first night does not read as a broken backup — the case
   that made two jobs look failed on 2026-11-20. A database that is present and cannot be staged is
   the opposite and still fails the job: that is data the backup could not read. Both halves of the
   rule are stated in `cluster/helm/backup/README.md` and at the top of `values.yaml`, and the
   tolerance is not permanent — case 3 is what notices.
2. **A stream stops advancing.** Every job can be green while a repository receives nothing. The
   verifier compares the newest snapshot *the nightly job wrote* against 26 hours and the
   repository's size against `budgetGiB`; `BackupStreamStale` alerts when a job's last success is
   older than 26 hours, `BackupJobAbsent` when the job itself is gone or has never succeeded — the
   case with no timestamp left to compare — and `BackupCopyStale` when the mirror job stops; the copy
   is excluded from `BackupStreamStale` so the two cannot report one fault twice. Only snapshots
   tagged `stream=<name>` count: a copy
   taken by hand in between, like the etcd copy from the 1.31 upgrade, lands in the same repository
   with a later timestamp, and reading it would make a stopped stream look fresh. A stream that grows
   past its budget means a row is carrying something it should not. The etcd uploads are checked on
   the same run: `backup-verify` asks each control-plane server for its newest object in `etcd/`,
   prints `etcd-s3 server=<name> file=… age_h=…`, and fails the morning when one is missing or older
   than 26 hours — a server that stops uploading looks exactly like a healthy one until the day it is
   needed.
3. **A `sqlite` row stops staging its database.** The job stays green: the claim itself is still
   backed up, so nothing fails, and a `db:` pattern that upstream moved or renamed matches nothing
   every night from then on. What disappears is the consistent copy the row exists for, the one a
   restore uses. The verifier reads the file list of the stream's newest snapshot and fails any
   `sqlite` row with nothing under `claims/<namespace>/<claim>/`, naming the row, so the fix is the
   row and not the job. A freshly installed application looks the same on its first night, which is
   the point: a database that never appears is visible the next morning rather than never.
4. **A `files` row stops holding what it exists for.** A row can resolve, be copied, and be empty:
   the PostgreSQL dumps live on a claim whose directory survives a stopped `postgres-dump` CronJob,
   so every stream stays green on a claim that stopped growing, and the 14-day retention removes the
   last usable dump without a single failed night. Two alert rules watch the producer itself —
   `PostgresDumpStale` past 26 hours and `PostgresDumpAbsent` when it is gone — and the verifier is
   the second half: a `files` row may declare `mustMatch`, and the `postgres-dumps` row declares
   `*.dump`, so a newest snapshot with no dump under that claim fails the morning run and names the
   row.
5. **The bucket is unreachable or the password is lost.** The jobs fail loudly; the password and the
   bucket's key pair are in Bitwarden (`homelab-backup-last-resort`), the password is copied into the
   two edge hosts' notes in that same vault so a reflashed Pi needs no cluster, and there is no copy
   outside it. Without it the bucket is ciphertext. That is the one loss no monitoring can repair, and
   it is why one vault holds the whole chain: [`runbooks/last-resort.md`](../runbooks/last-resort.md)
   is the page for the morning it happens.
6. **Nobody drills a restore.** The drill log is the only proof the bytes come back, and a year
   without a drill looks exactly like a healthy system. `RestoreDrillOverdue` warns when the newest
   row of that log is more than 90 days old, or when it cannot read the log at all; the fix is a
   drill, not a job. The log and its machine-readable copy are named in
   [`runbooks/restore.md`](../runbooks/restore.md#the-drill-log).

## The three warnings, and why they do not fail a night

A `sqlite` row whose claim holds no database yet prints `row-warning` and the job carries on
(case 1), and a row's `exclude` entry that matches nothing prints `exclude-unused` and the job
carries on as well. Both answer the same question — is this application installed and running, or is
this row describing a tree that is no longer there — and both are deliberately not failures: a
working night must not read as a broken backup, which is what an empty `cache/` on a first night
would look like.

The third is the `nfs` job's `unreadable path=<tag>` line. `restic` exits 3 when it saved its
snapshot and some source could not be read, and on those exports that is a permission the job cannot
fix: every export carries `root_squash` with the application's uid as anonuid (the same line in
`ansible/roles/nfs/templates/exports.j2` for each), so the
server checks each read with that uid — a file owned by another uid is unreadable whatever
capabilities the container holds, because `DAC_OVERRIDE` does not cross NFS. The Syncthing export is
also a live folder, where a file can vanish between restic's scan and its read. restic names every
file it could not read in the job's log; failing the night instead would leave the whole stream stale
over a file it was never going to carry. Every other non-zero exit still fails the job. It is how the
`nfs` stream stayed stale for a day over two files in the Syncthing `Scans` folder that the export's
uid could not read, on 2026-12-13.

The unused exclusion is the one that leaves nothing to spot in the snapshot: an excluded path is
absent whether or not it exists, so the verifier cannot see it. The node job therefore writes the
entries it could not match beside the staged databases, and `backup-verify` repeats them at 08:30 as
`exclude-unused stream=<name> row=<namespace>/<claim> pattern=<entry>`. It is a line, not a
`problem`: an exclusion that matches nothing does not lose data, it carries more than the matrix
says, and `budgetGiB` is the ceiling that bounds that. The five Plex entries that matched nothing
from 2026-11-20 to 2026-11-22 are the case this is written for: six green nights, 6.73 GiB of
poster art in every snapshot, and nothing anywhere that said a row's exclusion was doing nothing.
The `nfs` stream has no prepare step, so its job counts its own words: `backup-nfs.sh` prints
`exclude-unused path=<tag> pattern=<entry>` before an export's restic call when one of its words
matched nothing, with the same reading — a bare name at any depth, a path from the export's root. The
line stays in that job's log and the morning check reads it there: `kubectl -n backup logs job/<the
night's backup-nfs job>`, or in Loki, `{namespace="backup"} |= "exclude-unused"`. `backup-verify` does
not repeat it the way it does the node rows: the verifier reads snapshots, and the only writable tree
the nfs job has is the export itself, so a report it could see would have to be written into the
thing being backed up.

## What has been proved, and what has not

Proved on 2026-11-20: a database is copied through SQLite's backup API into a clean file even when
the claim is mounted read-only — a WAL database whose `-shm` cannot be created is first copied into
the staging directory, where the log is replayed and a committed frame is not lost. The two
ambiguous rows fail until they name their PV, and the values file resolves every row against the
live cluster's directories.

Proved on 2026-11-21: a snapshot restores. A scratch restic pod brought back the PostgreSQL dump
directory from `nodes-nas` (26 dumps plus `globals.sql`), Sonarr's `sonarr.db` from the staging
directory in `nodes-streaming` (which then passed `pragma integrity_check`), and one Syncthing photo
from `nfs` whose sha256 matched the live file. The three rows are in the drill log of
[`runbooks/restore.md`](../runbooks/restore.md).

Proved on 2026-11-22: the same read works with no cluster at all. `restic` on a laptop, given only
the values in the Bitwarden item, listed all four repositories and decrypted a tree from `nfs`; the
on-disk copies of the password were moved aside for the run. The row is in the drill log of
[`runbooks/restore.md`](../runbooks/restore.md) and the procedure is
[`runbooks/last-resort.md`](../runbooks/last-resort.md).

Proved on 2026-11-22, the put-back: Sonarr's claim was rebuilt from that morning's `nodes-streaming`
snapshot and the application ran from it. It was stopped, its tree moved aside inside the claim, the
restored database and configuration copied in, and it came back — 32 seconds down — answering its API
with the same 103 series and 566 episode files the database held, writing to the restored
`sonarr.db`, and syncing `Healthy` in ArgoCD. The procedure and the two traps that would trip a first
attempt (the pod selector, ArgoCD's self-heal) are in
[`runbooks/restore.md`](../runbooks/restore.md) §2.

Proved on 2026-11-22, the whole object state: the newest production etcd snapshot from
`nodes-streaming` was restored into a throwaway single-node K3s `v1.31.14+k3s1`, and 25 namespaces,
66 Deployments, 3 StatefulSets, 47 PVCs, 115 pods, 376 Secrets and 60 ArgoCD Applications came back.
A ConfigMap written before the restore was gone afterwards, the reset took 7 seconds and the start
9–11 more, and `backup-restic`'s `RESTIC_PASSWORD` was byte-identical to the local copy. The
procedure, the token requirement and the three failed attempts before it are
[`runbooks/restore-etcd.md`](../runbooks/restore-etcd.md).

Not proved: that restore on a live server, where the other two servers have to rejoin the reset node,
and a snapshot fetched from the OVH copy rather than from the node's own stream.
