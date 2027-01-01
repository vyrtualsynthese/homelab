# qbit-manage

Runs [qbit_manage](https://github.com/StuffAnThings/qbit_manage) on a schedule to delete
completed torrents and their files once they pass a seeding limit. It prevents the
download export on the NAS (`/mnt/ultrafaststorage/nfs`) from filling with torrents
that qBittorrent stopped but never removed. A second CronJob clears the
`missingFiles` entries whose files are already gone, so they do not pile up in
qBittorrent's error state.

It is a CronJob, not a Deployment: each run reads the live torrent list from the
qBittorrent API (`http://qbittorrent:8080`), applies the `default` share-limit group to
every completed torrent and deletes the ones that reached the limit.

## What it does on each run

- `commands.share_limits: true` only. Every other command is off, so the job never
  touches categories, tags, trackers or orphaned files.
- Container args are `python3 qbit_manage.py --run`. `--run` makes one pass and exits;
  the image's default command starts qbit_manage's built-in scheduler and never exits,
  which would make the Job run until `activeDeadlineSeconds`.
- Every completed torrent matches the one `default` group (`priority: 999`, no filter):
  `max_ratio: -1`, `max_seeding_time: 14400` minutes (10 days), `cleanup: true`,
  `share_limit_action: Default`, `add_group_to_tag: false`.
- When a torrent reaches the limit, qbit_manage queues it for cleanup. Its built-in
  cross-seed guard checks whether any file is shared with another torrent — a
  cross-seeded twin — and skips the deletion when it is, so a second copy's seeding is
  never broken. Torrents with no shared file are removed from qBittorrent with
  `delete_files=True`, which frees the disk space.
- The recycle bin is off (`recyclebin.enabled: false`). With it on, files would be
  moved to `/downloads/.RecycleBin`, still on the same disk; off, qBittorrent deletes
  them itself as root, which also covers trees the job's UID 1100 cannot write.

## Missing-files entries

Torrents whose content disappeared outside qBittorrent (for example a file a library
manager or a manual clean removed) stay in qBittorrent as `missingFiles`, progress 0.
`qbit_manage` cannot clear them: `share_limits_filter_completed: true` leaves progress
0 out of the list, and their seeding time is frozen below the limit, so they would sit
in the error state forever. They consume no disk space; they are only metadata.

The chart's second CronJob, `<release>-missing-files`, runs at minute 15 of every hour
with the same image and pod labels (so the network-policy allow already covers it). Its
Python script reads `/api/v2/torrents/info`, selects `state == "missingFiles"` whose
`content_path` no longer exists under `/downloads`, and posts their hashes to
`/api/v2/torrents/delete` with `deleteFiles=false`: it never deletes a file. Before
deleting anything it requires at least one healthy completed torrent's `content_path`
to resolve under `/downloads`; when the export is not mounted, nothing resolves and
the run skips without deleting.

A new pod's first connection to qBittorrent can be refused before the namespace
NetworkPolicy allows it: the 13:15 and 14:15 runs on 2026-12-26 each failed their
first pod on `Connection refused` and succeeded on the Job's retry. The script now
retries a refused or unreachable API itself, eight attempts two seconds apart, so a
run finishes without a failed pod.

The script is the `cleanup.py` key of the `<release>-missing-files` ConfigMap at
`templates/configmap-missing-files.yaml`. It is custom because qbit_manage 5.0.0 has no
command for `missingFiles`; the other qbit_manage commands (`rem_orphaned`,
`rem_unregistered`, `tag_nohardlinks`) do not cover this state.

## Configuration

`values.yaml` holds the chart values and the rendered `/config/config.yml` under the
`config:` key. `templates/configmap.yaml` exposes that as a ConfigMap mounted read-only
at `/config-src`. qbit_manage rewrites `config.yml` on startup to persist missing
defaults, and a ConfigMap mount is read-only, so an init container copies the file into
the writable `emptyDir` `/config/config.yml` before the main container starts. The pod's
`fsGroup: 1100` makes that `emptyDir` writable without root. Each scheduled run is a new
pod, so a config edit takes effect on the next run. **No Job needs deleting.**

```bash
kubectl -n media-stack delete job -l app.kubernetes.io/name=qbit-manage
```

The job authenticates to qBittorrent without credentials: the pod network is in
qBittorrent's `bypass_auth_subnet_whitelist`. No Secret is used. The network-policy
chart admits the call: `qbit-manage` is in qBittorrent's `accept` list and has its own
egress allow to `qbittorrent:8080` in `values/media-stack.yaml`.

`QBT_LOG_LEVEL=WARNING` keeps per-torrent trace lines out of Loki.

## Storage and node pin

The job is pinned to `nas` and mounts the host export `/mnt/ultrafaststorage/nfs` as
`/downloads`, the same directory qBittorrent serves as `/downloads`. `directory.root_dir`
is `/downloads` because both see the same path; `remote_dir` is not set.

`/config` is an `emptyDir` (qbit_manage creates `logs/` and `.backups/` there and rewrites
`config.yml`). An init container seeds `config.yml` from the read-only ConfigMap mount.

## Values

| Key | Default | Description |
|---|---|---|
| `image.repository` | `ghcr.io/stuffanthings/qbit_manage` | Image repository |
| `image.tag` | `v5.0.0@sha256:…` | Pinned tag and digest; `appVersion` matches its version |
| `args` | `python3 qbit_manage.py --run` | One pass then exit; `--run` is required under a CronJob |
| `schedule` | `0,30 * * * *` | Run every half hour |
| `timeZone` | `Europe/Paris` | Schedule timezone |
| `missingFiles.schedule` | `15 * * * *` | Missing-files cleanup CronJob schedule |
| `missingFiles.resources` | 10m CPU, 32Mi/64Mi memory | Missing-files cleanup container resources |
| `nodeSelector` | `kubernetes.io/hostname: nas` | Node holding the host export |
| `storage.downloads.hostPath` | `/mnt/ultrafaststorage/nfs` | Host path mounted at `/downloads` |
| `config` | see `values.yaml` | Rendered verbatim into `/config/config.yml` |
