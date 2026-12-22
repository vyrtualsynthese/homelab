# Where the data lives

> **In one line.** Each application's configuration sits on one machine's own disk, the media library
> sits on `nas` over NFS, and the configuration leaves the machine nightly while the media library does
> not.
>
> **Use it when** you are adding a claim, a pod will not start because of one, or you want to know what
> a backup would save · **Verified** 2026-12-15 · **Kind:** explanation
>
> **Sources** `cluster/helm/media-stack/qbittorrent/values.yaml`,
> `cluster/helm/backup/values.yaml`, `ansible/roles/nfs/templates/exports.j2`,
> `ansible/roles/disks/defaults/main.yml`, `ansible/roles/union/defaults/main.yml`, the live
> `StorageClass` and `PersistentVolume` objects

## Two storage worlds

**Configuration** — what an app writes for itself: settings, a small database, its index — goes on
`local-path`, the default class: a directory on the disk of whichever machine the pod lands on, with
`strategy: Recreate` so only one pod opens it at a time.

**Shared media** goes on an NFS class: a directory that already exists on a `nas` export, mounted by
whichever pod reads it, so one library serves them all.

On `nas` those exports are one folder that is really six disks: `/mnt/hdd0` to `/mnt/hdd5`, each an
ext4 filesystem, presented as a single mergerfs **union** at `/mnt/storage` — each disk in the union
is a **branch** in mergerfs's words — with a SnapRAID copy — the **parity** — above them. Every one
of the six mounts carries `nofail`, so a disk that dies no
longer keeps `nas` from booting. The price is that the union comes up with one branch fewer: the media
on the missing disk is invisible through `/mnt/storage`, and nothing about the union looks broken,
it just has less room. `MergerfsBranchMissing` is the rule that says so
([alerts](../reference/alerts.md#alerting)); it reads the six mounts and the union's own size, so a
branch that is not mounted and a mounted disk the union left out both reach a person.

A `local-path` directory is a path on one node's filesystem, so a pod elsewhere cannot mount it —
hence the pinning rule in [nodes.md](nodes.md). NFS serves one copy to many readers; replicated
storage, the same volume on two machines, was Longhorn, gone for the reason in
[Why the estate is shaped this way](https://github.com/vyrtualsynthese/handbook/blob/main/docs/estate/why-it-is-shaped-this-way.md).

There is one third case, and only one: a pod that runs **on the machine exporting the data** can mount
the export root as a host path, so its writes never go through an NFS client. `qbittorrent` does that
for `/downloads`, with the 2026-11-25 move — the same directory the *arrs read over NFS, on the same
disk. The
rule that keeps it from spreading: a host path is only for a directory the node itself already owns
and exports, it is pinned to that node, and it names the path with `type: Directory` so a missing
export fails the pod instead of creating an empty tree. Nothing else in the cluster mounts a host
path for its data.

## Claims and names

A configuration claim is `<app>-config`, `128Mi` unless there is a reason: configuration is small, and
GiB-sized guesses proved wrong. Three claims are larger with a measured reason beside the size:
`calibre-web-automated` at `10Gi` and `kavita` at `2Gi` for their book-sized files, and
`qbittorrent`'s config claim at `2Gi` because its resume data alone is 156 MB — one `.fastresume` per
torrent, which is why it moved off NFS on 2026-11-25 rather than being copied around. It moved again
that evening, to `nas`, because the claim follows the pod and the pod follows the export; its
WireGuard claim went with it.

![Configuration on local-path per node, the media library on NFS classes from nas, and the four NFS claims the 2026 rebuild replaced](../assets/diagrams/storage.svg)

The [stabilisation design](../superpowers/specs/2026-11-10-homelab-stabilisation-design.md#82-storage-classes)
keeps a smaller named set and retires the rest; the NFS tail of that sweep landed on 2026-11-19, and
the classes below are what remains.

| Class | Binding | Used by |
|---|---|---|
| `local-path` (default) | WaitForFirstConsumer | every configuration claim, on that node's own disk |
| `plex-media` | Immediate | film and television |
| `nfs-audio` | Immediate | music |
| `nfs-books` | Immediate | the books library |
| `qbittorrent-download` | Immediate | the downloads queue: the *arrs, unpackerr and FileBrowser mount it, and with the 2026-11-25 move qBittorrent reads the same directory from `nas` as a host path |
| `nfs-syncthing` | Immediate | Syncthing's folder |
| `stash-nfs` | Immediate | assets and documents: koillection's uploads are provisioned into this export, and FileBrowser reads the same directory |
| `traefik-nfs` | Immediate | Traefik's certificate store |
| `nfs-paperless` | Immediate | Paperless-ngx's document archive, consume folder and export |

Every NFS class there is a directory on a `nas` export, declared by its own release of the wrapper
chart at `cluster/helm/nfs/provisioner/`: one chart, eight releases, one values file each. Two more
classes, `nfs-plex` and `nfs-ssd`, belonged to provisioners that existed only in the cluster — no
chart, no Application, no claim on either. They were uninstalled on 2026-11-19 with
`helm uninstall nfs-hdd nfs-ssd -n default`.

**Helm does not deploy them.** They were installed by hand in 2023 and 2024, before ArgoCD, so
the cluster also carried eight Helm release records — Helm's own note of what it installed, kept as
Secrets — each claiming the same nine objects the chart renders. All eight were deleted on
2026-11-20 with `kubectl -n <namespace> delete secret -l owner=helm,name=<release>`, which removes
the note and leaves the objects to ArgoCD. Running `helm uninstall` there would have deleted the
live provisioner Deployment, its RBAC and its class, and only a sync would bring them back. The two
stray provisioners above are the opposite case: nothing in git declared their objects, so
`helm uninstall` was the right tool for them and is not for the releases this chart declares.

`local-path` is hostPath-backed: `fsGroup` does nothing, and `runAsUser` on a claim another UID wrote
makes `/config` unreadable. The safe order is in the chart contract —
[changing the UID breaks the config volume](../charts/README.md#changing-the-uid-breaks-the-config-volume).

## The binding trap

`local-path` binds on first consumer: the directory is created on the node where the first pod using
the claim lands. That schedule decides where the data lives; a pin added later does not move it.

The failure is a chart rebuild. `lidarr`, 2026-11-13: the claim bound to `nuc0` because the old pod's
affinity made it eligible, then the sync replaced the pod with one pinned to `streaming`. It stayed
`Pending` with `1 node(s) didn't find available persistent volumes to bind` — an event naming where the
pod may not run, not where the volume is.

Recovery while the claim holds nothing: delete the claim, let ArgoCD recreate it, then **delete the
pod**; otherwise the scheduler keeps queueing it against the old claim's identity. A `Retain` volume
stays as `Released` — delete it and its directory. The habit that avoids it: scale the old Deployment
to zero before the first sync that creates the claim.

A claim that holds data and has to change node is the same trap with an extra step: the data is copied
first, then the claim **and** its released volume are deleted, and the new claim is bound on the new
node by its first consumer. [`runbooks/qbittorrent-to-nas.md`](../runbooks/qbittorrent-to-nas.md) is
that sequence worked in full, with the rollback.

## Four volumes that carried a deletion mark

Longhorn is gone: the driver, its classes and custom resources, the namespace, all twenty-six volumes
and all six claims were cleared on 2026-11-18 and 2026-11-19. The record of how is
[the Longhorn page](../cleanup/longhorn-disposition.md).

Four volumes were asked to delete on 2023-12-06. The deletion was blocked because each was bound to a
live claim, and a deletion timestamp cannot be cleared on a running object, so the mark survived
every rebuild since:

| Volume | Claim | Mounted by | What it holds |
|---|---|---|---|
| `pv-traefik-nfs` | `kube-system/pvc-traefik-nfs` | the `traefik` Deployment on `streaming` | the ACME certificate store, `/mnt/storage/traefik` |
| `pv-plex-media` | `media-stack/pvc-plex-media` | `plex`, `sonarr`, `sonarr-anime`, `radarr`, `radarr-anime`, `bazarr`, `bazarr-anime` | film and television, `/mnt/storage/nfs/plexmedia` |
| `pv-stash-nfs-nfs-stash` | `media-stack/pvc-stash-nfs-nfs-stash` | the `stash-nfs` provisioner | assets and documents, `/mnt/storage/nfs/stash`, the export FileBrowser reads |
| `pv-nfs-qbittorrent-download-nfs-subdir-external-provisioner` | `media-stack/pvc-nfs-qbittorrent-download-nfs-subdir-external-provisioner` | `unpackerr`, `sonarr`, `sonarr-anime`, `radarr`, `radarr-anime`, `lidarr` — qBittorrent leaves this list with the 2026-11-25 move and reads the same directory from the host | the downloads queue, `/mnt/ultrafaststorage/nfs` |

ArgoCD reads an object marked for deletion as still going away, so those four Applications —
`plex-media`, `nfs-qbittorrent-download`, `stash-nfs`, `traefik-nfs` — reported `Progressing` and
never `Healthy`, while their provisioners and every claim they served worked normally. The four
classes whose volume was not marked (`books-media`, `nfs-audio`, `nfs-qbittorrent-config`,
`nfs-syncthing`) read `Healthy` throughout, which was the tell.

They were kept as they were by decision on 2026-11-20, then rebuilt on **2026-11-21**, because a
`Progressing` Application that can never settle is a standing false alarm on the health page, and its
cause was a leaked mark rather than a fault worth watching.

Replacing one costs a few seconds and no downtime. The order per Application:

1. delete the claim (`kubectl delete pvc … --wait=false`). The claim then sits `Terminating` behind
   `kubernetes.io/pvc-protection`, so clear that one finalizer from the claim — safe, because the
   volume's reclaim policy is `Retain` and the directory on `nas` is not touched by any of this;
2. with the claim gone, the volume loses the `kubernetes.io/pv-protection` finalizer and its pending
   deletion from 2023 completes;
3. ArgoCD's self-heal recreates claim and volume from the provisioner chart in the same pass.

Do the least critical Application first and `traefik-nfs` last, since it holds the ACME store.

Running pods keep their NFS mounts: the kubelet holds the mount until the pod goes, and no pod is
restarted by this. The NFS directory is never touched — the volumes are all `Retain`, and the data
lives on `nas` at the paths above. Verified after the four swaps: no volume carries a deletion
timestamp, the four Applications are `Synced`/`Healthy`, every consumer pod kept its start time and
restart count, and `acme.json` in `pv-traefik-nfs` stayed byte-identical (417,415 bytes), so no
certificate was re-issued.

The deletion marks were never in git and a sync can neither create nor clear them, so no manifest in
this repository changed for them. To check for a new one:

```bash
kubectl get pv -o json \
  | jq -r '.items[] | select(.metadata.deletionTimestamp != null) | .metadata.name'
```

Expected: nothing. A name in that list is a volume to rebuild with the procedure above, in the same
change as its claim. Patching the volume's finalizer alone deletes the object under a live claim and
leaves the claim `Lost`; the data survives on the NAS, but nothing is mounted.

## Backups

Every stateful claim a row names is copied to one OVH bucket nightly, encrypted and deduplicated,
with the PostgreSQL dumps and their roles, four host `/etc` directories and the books library:
[Backups](backups.md) is the list and the schedule. The bytes come back: the
[drill log](../runbooks/restore.md#the-drill-log) records snapshots restored on 2026-11-21, Sonarr's
claim rebuilt from one on 2026-11-22, and an etcd snapshot restored into a throwaway cluster on
2026-11-22 and again on 2026-11-26 — the monthly drill is what keeps that true.

The media library, the music and the stash library are **not** backed up: one copy on `nas`, by
decision, and a fire ends them. The old paths — the K3s script that dumps a SQLite file this etcd
cluster lacks, the NAS script writing to a MinIO path deleted in July 2024, PostgreSQL's `pg_dumpall`
into a dead Longhorn claim, Syncthing's restic job that never succeeded — are recorded in the
[audit](../audit/observability-storage.md#3-backups) and are not what runs now.

The one thing with two copies by hand is the internal CA's root key: a password-manager note and an
offline USB stick ([runbooks/internal-ca.md](../runbooks/internal-ca.md)). Which claim belongs to
which app: [applications.md](applications.md).
