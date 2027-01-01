# Backup second copy at Scaleway — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Four nightly `restic copy` runs write the four cluster repositories into `ashudev-homelab-backup-2` at Scaleway (`fr-par`), so losing OVH no longer loses every copy; the mirror is pruned with the primary's retention.

**Architecture:** One `backup-copy` CronJob in `cluster/helm/backup` runs `restic copy` per non-external stream, reading the OVH repository as native S3 and writing the Scaleway one through an `rclone` remote configured from environment variables (restic cannot hold two S3 key pairs in one process). An init container installs the pinned rclone binary into an emptyDir. The weekly `backup-prune` job prunes the mirror after the primary, with the same flags.

**Tech Stack:** Helm (the `backup` chart), restic 0.19.1, rclone 1.76.1, Kubernetes CronJob, `hack/` checks.

**Spec:** `docs/superpowers/specs/2026-12-09-backup-scaleway-mirror-design.md`

## Global Constraints

- Mirror URL of a stream: `rclone:scw:ashudev-homelab-backup-2/<stream>`. Primary URL stays `s3:https://s3.gra.io.cloud.ovh.net/ashudev-homelab-backup/<stream>`.
- Secrets: `backup/backup-restic` keeps its three keys (`RESTIC_PASSWORD`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`); a new `backup/backup-mirror` holds `MIRROR_PASSWORD`, `SCW_ACCESS_KEY_ID`, `SCW_SECRET_ACCESS_KEY`, read by `backup-copy` and `backup-prune` alone. The chart creates and initialises nothing.
- In the copy job: `RESTIC_PASSWORD` ← `MIRROR_PASSWORD` (explicit `env` shadowing the `envFrom` entry); the primary's password is mounted as the Secret key `RESTIC_PASSWORD` at `/secrets/primary/password` and passed as `--from-password-file`, because restic 0.19 reads no `RESTIC_FROM_PASSWORD` for `copy`; `AWS_*` stay the OVH pair.
- In the prune job: `RESTIC_PASSWORD` stays the primary's from `envFrom`; each mirror command is prefixed `RESTIC_PASSWORD="$MIRROR_PASSWORD"`.
- rclone remotes from env only, no config file: `RCLONE_CONFIG_SCW_TYPE=s3`, `RCLONE_CONFIG_SCW_PROVIDER=Scaleway`, `RCLONE_CONFIG_SCW_REGION=fr-par`, `RCLONE_CONFIG_SCW_ENDPOINT=https://s3.fr-par.scw.cloud`, `RCLONE_CONFIG_SCW_ACCESS_KEY_ID` and `RCLONE_CONFIG_SCW_SECRET_ACCESS_KEY` from the Secret.
- Only non-`external` streams are copied: the four cluster repositories. The two edge repositories stay out (follow-up card).
- Schedule `0 7 * * *`, timeZone `Europe/Paris`, `nodeSelector kubernetes.io/hostname: nas`, `concurrencyPolicy: Forbid`, `backoffLimit: 0`, memory limit 1Gi, `automountServiceAccountToken: false`, `allowPrivilegeEscalation: false`, capabilities dropped.
- The mirror prune uses the same `keep-*` flags as the primary's, from the same `backup.retention` helper.

## Review Focus

- A night where one stream's backup failed: the copy must still copy the others and the job must fail at the end, not on the first error.
- rclone absent from `PATH` in the restic container: the copy must fail loudly, not run with an empty source.
- A stream whose mirror repository was never initialised: `restic copy` must name it, and the runbook is the fix.
- The `restic copy` destination lock: two runs (manual + timer) must not corrupt the mirror; `--retry-lock` and `concurrencyPolicy: Forbid`.
- A new cluster stream added to `values.yaml`: it appears in the copy and in the mirror prune with no second edit.

---

### Task 1: values, helper and the rclone image

**Files:**
- Modify: `cluster/helm/backup/values.yaml` (after `repository:`, and under `image:`)
- Modify: `cluster/helm/backup/templates/_helpers.tpl`

**Interfaces:**
- Produces: `include "backup.mirrorRepository" (dict "root" $ "name" "nodes-nas")` → `rclone:scw:ashudev-homelab-backup-2/nodes-nas`; `include "backup.image" (dict "root" $ "name" "rclone")` → `rclone/rclone:1.76.1`.

- [x] **Step 1: Add the `mirror:` block** with the comment that records why rclone is in the path and what an uninitialised mirror does.
- [x] **Step 2: Add `image.rclone`** pinned to `1.76.1` with a `# renovate: datasource=docker` annotation, matching the other images.
- [x] **Step 3: Add the `backup.mirrorRepository` helper** beside `backup.repository`, returning the rclone URL.
- [x] **Step 4: Render** `helm template test cluster/helm/backup -f cluster/helm/backup/values.yaml` and confirm the values parse and the helper is reachable from Task 2's template.

### Task 2: the copy script and the CronJob

**Files:**
- Modify: `cluster/helm/backup/templates/configmap-scripts.yaml` (`copy.sh` entry, beside `prune.sh`)
- Create: `cluster/helm/backup/templates/cronjob-copy.yaml`

**Interfaces:**
- Consumes: `backup.mirrorRepository`, `backup.repository`, `backup.image`, `backup.labels`.
- Produces: a CronJob `backup-copy` whose pod has an init container filling `/shared/rclone` from the `rclone` image, and a restic container running `/scripts/copy.sh` with `PATH=/shared:…`.

- [x] **Step 1: Write `files/copy.sh`** — no `set -e`, a `failed` flag, one `restic -r <mirror> copy --from-repo <primary> --from-password-file /secrets/primary/password --retry-lock 2h` per non-external stream, rendered from `.Values.streams` the way `prune.sh` is. Each stream's result prints `copy <stream> ok|failed`.
- [x] **Step 2: Register it in `configmap-scripts.yaml`** (`copy.sh:` beside `prune.sh`) — rendered inline, because it loops over `.Values.streams` the way `prune.sh` does and a `.Files.Get` file cannot be templated.
- [x] **Step 3: Write `cronjob-copy.yaml`** per the Global Constraints, with the init container, the envFrom and the explicit env overrides.
- [x] **Step 4: Render and check** the job's env and command: `helm template test cluster/helm/backup -f cluster/helm/backup/values.yaml --show-only templates/cronjob-copy.yaml`.

### Task 3: mirror pruning

**Files:**
- Modify: `cluster/helm/backup/templates/configmap-scripts.yaml` (the rendered `prune.sh`)

**Interfaces:**
- Consumes: `backup.mirrorRepository`, `backup.retention`.
- Produces: after each primary `forget`, a second `forget` with the same flags against the mirror.

- [x] **Step 1: Extend the rendered loop** — after the primary `restic … forget … --prune || failed=1`, run it once per repository through one `forget` function, the second call against `{{ include "backup.mirrorRepository" … }}` with `MIRROR_PASSWORD`, and print `prune <stream> mirror: …`.
- [x] **Step 2: Render the prune ConfigMap** and diff the two command blocks: same flags, different repository.

### Task 4: the runbook and the pages

**Files:**
- Create: `docs/runbooks/backup-mirror.md`
- Modify: `docs/how-it-works/backups.md` (`## One bucket, four repositories` and a new `## The second copy` section)
- Modify: `docs/runbooks/restore.md` (a line on restoring from the mirror)
- Modify: `docs/secrets.md` (the three new keys)
- Modify: `mkdocs.yml` (nav entry for the new runbook)

**Interfaces:**
- Consumes: the URLs and Secret key names above.
- Produces: the one-time init procedure, the versioning drill, and the page a restore reaches for.

- [x] **Step 1: `docs/runbooks/backup-mirror.md`** — a procedure page: the one-time `restic init --from-repo … --copy-chunker-params` per stream with the exact env, the first-copy check (`restic snapshots` side by side), and the versioning drill (delete an object, list versions, restore it), with the drill log table.
- [x] **Step 2: `docs/how-it-works/backups.md`** — a plain-words section: what the second copy is, its cost inside the free tier, the 30-day noncurrent window, and what defeats it. Explain rclone in one clause.
- [x] **Step 3: `docs/runbooks/restore.md`** — one short section: when you reach for the mirror and the command shape.
- [x] **Step 4: `docs/secrets.md`** — the three keys, where they come from (`scaleway-homelab-backup`), and which job reads them.
- [x] **Step 5: Check the pages** — `hack/check-docs.sh --base origin/develop` (links, nav, cited paths, banner on touched pages) and `python3 -m pytest -q hack/tests`.

### Task 5: apply, initialise, verify

**Files:** none.

- [x] **Step 1: Add the Secret keys** — `MIRROR_PASSWORD` generated and written into the Bitwarden note `scaleway-homelab-backup` first, the Scaleway pair from the same note (`SCW_S3_*`), and the three in their own `backup-mirror` Secret: the security pass found that `backup-restic`, which every job on every node reads, must not hold a key that writes the mirror.
- [ ] **Step 2: Sync the `backup` Application** after the merge and confirm the CronJob exists with the right env. Automatic sync is on for this Application, so the merge is the apply.
- [x] **Step 3: Initialise the four mirror repositories** with the runbook's command.
- [x] **Step 4: Run the copy by hand** — the same `restic copy` command from a container, before the chart was live: 4 streams, ~9 GB moved, exit 0.
- [x] **Step 5: Verify** — every mirror snapshot's `original` field is the primary's snapshot ID, and the four sets match (18/23/26/45); raw size per mirror reads 0.4/0.2/5/3 GB; the mirror prune was run once against `nodes-nas` and worked. The card's "same snapshot IDs" line is wrong: `restic copy` re-encrypts, so the mirror has its own IDs and records the source in `original`. The versioning drill is still to run.
