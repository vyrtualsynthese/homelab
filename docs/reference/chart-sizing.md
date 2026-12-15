# Chart sizing: the reviewed set

> **In one line.** Every chart below has been measured against Prometheus and either adjusted or
> confirmed adequate; anything absent sets a request and a limit nobody has checked.
>
> **Use it when** you are setting a memory request or limit, or an audit asks which numbers are
> evidence and which are guesses · **Verified** 2026-12-15 · **Kind:** reference
>
> **Sources** the Prometheus samples named under each table, read from the cluster
> `container_memory_working_set_bytes` on the dates in the headings, and the values file of each
> chart under `cluster/helm/`

Requirement 14 is a floor, not a target. This table is the record of which charts have actually been
measured against Prometheus, so a later audit can tell a settled number from an unexamined one
instead of re-deriving every chart and reporting the same findings again.

**Only the charts in the tables below have been sized against real data.** Anything absent is
"sets a request and a limit, never measured" — worth a measurement, not worth an incident. A chart
is re-measured when the app itself changes (new image, new library, new feature) or when this table
is more than six months old; not because someone noticed the number is round.

Source for the 2026-11-18 pass: the **6 days of history Prometheus retained then** (5 days queried, to
leave margin), `container_memory_working_set_bytes` (working set — file cache included — not RSS),
p95 and max per container. The card that asked for this pass said 14 days; the retention is the
limit, and the window is written into every chart's `values.yaml` so the next reader knows what the
number covers. The TSDB keeps **90 days** now, so the window a pass uses is what the app has lived,
bounded by that retention. Method: **request = p95**, **limit = peak × 1.5**, CPU request 10–100m
and no CPU limit.

The monitoring stack is sized in the same way but recorded with the rest of its facts, in
[`observability-conventions.md#resource-sizing`](../observability-conventions.md#resource-sizing): it
is one page per stack here, not two tables that can drift.

## Adjusted on 2026-11-18

| Chart | p95 / peak | Request was → now | Limit was → now | Why |
|---|---|---|---|---|
| `ashuvidz-website` nginx | 24Mi / 24Mi | 128Mi → **32Mi** | 192Mi → **128Mi** | The site serves files from disk: memory does not track page size. The limit covers the `git clone` init container too, which runs for seconds and has no sample to size from. Measured on the Bitnami image the chart has since replaced; re-measure once the new one has history |
| `ashuvidz-website` git-syncer | 21Mi / 25Mi | 128Mi → **32Mi** | 192Mi → **64Mi** | One `git pull` a minute; the limit is 2.5× the peak |
| `media-stack/autobrr` | 417Mi / 681Mi | 192Mi → **448Mi** | 768Mi → **1Gi** | Grew well past the reference chart's first-day sample |
| `media-stack/bazarr` | 398Mi / 691Mi | 384Mi → **416Mi** | 1.5Gi → **1.25Gi** | Request was below p95; limit reserved 2.2× the peak |
| `media-stack/bazarr-anime` | 467Mi / 1300Mi | 384Mi → **480Mi** | 1.5Gi → **2Gi** | The anime library's subtitle scan is the peak |
| `media-stack/calibre-web-automated` | 465Mi / 789Mi | 512Mi → **480Mi** | 2Gi → **1.25Gi** | The 2Gi limit reserved 2.5× the peak |
| `media-stack/cross-seed` | 130Mi / 323Mi | 128Mi → **160Mi** | 512Mi (unchanged) | Request was a hair below p95 |
| `media-stack/flaresolverr` | 382Mi / 912Mi | 256Mi → **416Mi** | 1Gi → **1.5Gi** | The Chromium peak, not the idle footprint |
| `media-stack/kavita` | 550Mi / 954Mi | 256Mi → **576Mi** | 1Gi → **1.5Gi** | Chapter page cache holds the memory |
| `media-stack/lidarr` | 1104Mi / 1836Mi | 512Mi → **1.125Gi** | 2Gi → **2.75Gi** | The 2026-11-13 sample understated the scan by half — again |
| `media-stack/maintainerr` | 325Mi / 702Mi | 256Mi → **352Mi** | 1Gi → **1.25Gi** | Request was below p95 |
| `media-stack/prowlarr` | 339Mi / 678Mi | 256Mi → **352Mi** | 1Gi (unchanged) | Request was below p95 |
| `media-stack/radarr` | 276Mi / 477Mi | 256Mi → **288Mi** | 1Gi → **768Mi** | Limit reserved 2.1× the peak |
| `media-stack/radarr-anime` | 299Mi / 634Mi | 256Mi → **320Mi** | 1Gi (unchanged) | Request was below p95 |
| `media-stack/seerr` | 286Mi / 733Mi | 320Mi (unchanged) | 512Mi → **1.25Gi** | Peak is 1.4× the old limit, not 1.5× |
| `media-stack/sonarr` | 308Mi / 1075Mi | 384Mi (unchanged) | 1.5Gi → **1.75Gi** | Peak filled the old limit to 70 % |
| `media-stack/sonarr-anime` | 1109Mi / 1911Mi | 512Mi → **1.125Gi** | 2Gi → **3Gi** | This library's scan is the heaviest in the stack |
| `media-stack/tautulli` | 135Mi / 334Mi | 128Mi → **160Mi** | 512Mi (unchanged) | Request was a hair below p95 |
| `media-stack/unpackerr` | 34Mi / 472Mi | 64Mi (unchanged) | 1Gi → **768Mi** | 768Mi is still 1.6× the extraction peak |
| `exportarr` sidecars (8) | 26Mi / 38Mi | 56Mi → **32Mi** | 112Mi → **64Mi** | Reserved twice what the sidecar holds |
| `media-stack/plex` exporter sidecar | 19Mi / 37Mi | 64Mi → **32Mi** | 128Mi → **64Mi** | Same |
| NFS provisioners (8 releases of `nfs/provisioner`, measured 2026-11-18) | 49Mi / 99Mi | none → **64Mi** | none → **192Mi** | `resources: {}` while they were vendored charts |
| `media-stack/qbittorrent` vpn sidecar | 15Mi / 22Mi | 64Mi → **16Mi** | 128Mi → **64Mi** | Kernel tunnel buffers are not charged to the container |

Two init containers in `qbittorrent` (`wait-for-downloads`, `init-qbittorrent`) run for seconds,
shorter than the scrape interval, so there is no sample to size them from. They now carry a
protection ceiling only, with the reason next to the values.

## Kept, with the reason

| Chart | Request / limit | Why it did not move |
|---|---|---|
| `media-stack/qbittorrent` | 6Gi / 12Gi | 9.5Gi p95 is download page cache; RSS was 0.24Gi on 2026-11-13. The request stays at RSS, the limit at 12Gi |
| `media-stack/qbittorrent-exporter` | 32Mi / 128Mi | 86Mi peak sits inside the 128Mi limit; re-measure after the next image bump |
| `media-stack/recyclarr` | 256Mi / 512Mi | Recyclarr 9 is a resident server, so the old 128Mi request no longer fits. Upstream measured one server syncing a Sonarr and a Radarr at ~280Mi peak (~150Mi reclaimable file cache); this is its starting point, not a cluster measurement yet. Re-measure from Prometheus after the first week |

## Adjusted on 2026-12-15

| Chart | p95 / peak | Request was → now | Limit was → now | Why |
|---|---|---|---|---|
| `thelounge` | 112.8Mi / 114.0Mi | 80Mi → **128Mi** | 128Mi → **192Mi** | The 2026-11-19 sample came from the 98-day 4.4.3 pod; the 4.5.2 pods reached 106.6–114.0Mi over 30 days, 89 % of the old 128Mi limit and below the 1.5× rule. The new limit is peak × 1.5 (171.0Mi) rounded up |

## Adjusted on 2026-12-14

| Chart | p95 / peak | Request was → now | Limit was → now | Why |
|---|---|---|---|---|
| `media-stack/plex` | 2.19GiB / 3.90GiB | 2Gi (unchanged) | 4Gi → **6Gi** | Three pods reached 3.71–3.90GiB in 30 days, and on 2026-12-14 a replacement pod's cgroup hit the 4GiB limit and the kernel killed its transcoder processes. 6Gi is the peak × 1.5 rule; the request stays at the measured steady state. The transcode emptyDir moved 10Gi → 20Gi in the same change after its old limit evicted a pod on the same night. |

## Carried over on 2026-11-20

| Chart | p95 / peak | Request / limit | Why |
|---|---|---|---|
| `ashudev-website` nginx | not measured | 32Mi / 128Mi | Carried from `ashuvidz-website`, which serves the same files from disk. The clone init container has no sample to size from either way |
| `ashudev-website` git-syncer and clone | not measured | 32Mi / 64Mi | Same reason; one `git fetch` a minute on a small tree. Re-measure once the pod has history |

## Measured on 2026-11-22

The 7 days to that date, the same method as the 2026-11-18 pass. This pass also
found the limit that was actually tight: `renovate` at 90 % of its 1Gi ceiling.

| Chart | p95 / peak | Request was → now | Limit was → now | Why |
|---|---|---|---|---|
| `renovate` | 915Mi / 917Mi | 256Mi → **1Gi** | 1Gi → **1.5Gi** | The request was a guess made when a run was shorter than the scrape interval; three scheduled and three manual runs now have samples. The 1Gi limit left 11 % of headroom for a large dependency graph |
| `filebrowser` | 100Mi / 110Mi | 64Mi → **128Mi** | 256Mi (unchanged) | The request was below the working set. Its 500m CPU limit was removed in the same change |
| `n8n` | 385Mi / 387Mi | 256Mi → **448Mi** | 768Mi (unchanged) | The request was below the working set; the limit already covers 2× the peak |
| `authentik-server` | 653Mi / 653Mi | 512Mi → **768Mi** | 1Gi (unchanged) | The request was below p95; the limit is peak × 1.57 |
| `argocd` (7 components) | controller 340/408, repo-server 227/714, server 57/74, dex 68/71, applicationSet 39/51, notifications 34/39, redis 23/24 MiB | none → p95 per component | none → peak × 1.5 per component | Every ArgoCD container was BestEffort: no request, no limit. per-component values are in `cluster/helm/argocd/values.yaml` |

`media-stack/qbittorrent` was re-checked and left alone: 12,256Mi peak over the
window, 99.4 % of its 12Gi limit, but that is the download page cache its chart
already documents, and no container was OOM-killed.

### CPU limits removed on 2026-11-22

The house rule is no CPU limit, and by this pass 20 containers still carried one.
Prometheus showed what the ceilings cost over the 7 days to 2026-11-22:
`postgres` was throttled for 12,736 seconds, and its exporter for 8,796, which
was 61 % of its CFS periods. The limit was removed from `postgres`, its exporter,
the dump and bootstrap jobs, the four `backup` CronJobs, `filebrowser`,
`local-path`, and the GPU operator (whose 500m came from the upstream chart's
default and is dropped with `cpu: null`, which only works because the
Application passes the chart's `values.yaml` as a Helm override — the same way
`dashy` and `authentik` do; as a chart default a null deletes nothing).

The same window showed a standalone `node-feature-discovery` v0.17.1 install,
in its own namespace and outside GitOps, throttled for tens of thousands of
seconds across its four workers. It is not in this repo and no chart here
creates it; it disappeared from the cluster during the pass, and its last
Prometheus sample is 2026-11-22T02:59Z, so there is nothing left to remove. The
GPU operator's own NFD (`v0.20.1`, in `gpu-operator`) sets no CPU limit.

## Measured on 2026-12-11

The 16 days since `crowdsec-web-ui` first ran on 2026-11-25, the same method as
the earlier passes.

| Chart | p95 / peak | Request was → now | Limit was → now | Why |
|---|---|---|---|---|
| `security/crowdsec-web-ui` | 374Mi / 389Mi | 128Mi → **384Mi** | 512Mi → **640Mi** | First measurement since the app's first day. The old 128Mi request was 34 % of p95 and the old 512Mi limit 1.3× the peak, below the method's 1.5×; the new limit is peak × 1.5 (583.5Mi) rounded up |

## Enforced by the method, not by these numbers

No CPU limit anywhere, and CPU requests stay at 10–100m. CPU is compressible: a limit throttles the
burst the app needs and protects nothing, while a truthful small request is all the scheduler needs
to place the pod.

## History

The 2026-11-13 pass (commit `5a5432a0`) measured 18 charts against 39 h of history, raised eight
limits that sat within 6–20 % of their peak, released about 1.25 GiB of reservations and gave
`guacamole`, `syncthing` and `pgadmin` their first `resources` block. Its table is superseded by the
one above; `git show 5a5432a0` has it, with the reasoning, if a number needs explaining.
