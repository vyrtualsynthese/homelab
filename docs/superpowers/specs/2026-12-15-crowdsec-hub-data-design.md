# CrowdSec hub data: GeoIP and bot lists — design

2026-12-15.

## Intent

Give the CrowdSec LAPI and both agent pods the official hub data files they
already expect: `GeoLite2-City.mmdb`, `GeoLite2-ASN.mmdb`, the crawler/SEO bot
lists and the Cloudflare CDN lists. Today the hub items that read them
(`crowdsecurity/geoip-enrich` and `crowdsecurity/whitelist-good-actors`, which
pulls the `cdn-whitelist`, `seo-bots-whitelist` and
`google-special-crawlers-whitelist` postoverflows) are installed, but the files
are missing under `/var/lib/crowdsec/data`, so the LAPI logs missing-file errors
at every start and alerts carry no country, ASN or coordinates.

The official downloader is CrowdSec's own `cscli hub upgrade`; it is the
mechanism upstream provides for hub data and needs no new script or image.

## What is true today

- The LAPI runs the chart's custom `docker_start.sh` (from the upstream chart),
  which does not run the image entrypoint's `prepare_hub`; its config claim has
  the hub item YAMLs, its data claim is the 1 GiB `crowdsec-db-pvc`.
- The agents run the image's `docker_start.sh`, which only runs `cscli hub
  upgrade` when `/var/lib/crowdsec/data` is a mounted volume. Neither agent
  mounts one.
- The LAPI and both agents publish `cs_features{feature="bot_detection"} = 0`.
  In CrowdSec v1.8.3 that flag is raised only by an AppSec source with a
  challenge runtime; the LAPI and agent log processors never raise it, data
  files or not. The card's verification sentence treats this flag as the data
  indicator; the real observable is the absence of missing-file errors and
  GeoIP fields on alerts (plus AppSec's own metric if its challenge config is
  ever enabled).

## Design

**LAPI — init container on the data and config claims.** Add
`crowdsec.lapi.extraInitContainers` using the same pinned CrowdSec image, with
the chart's existing `crowdsec-config` and `crowdsec-db` volumes mounted at
`/etc/crowdsec` and `/var/lib/crowdsec/data`. It copies staging config only if
the config claim is empty, then runs:

```sh
cp -nR /staging/etc/crowdsec/* /etc/crowdsec/ 2>/dev/null || true
timeout 120 cscli hub update --with-content || true
timeout 120 cscli hub upgrade || true
```

Every failure ends in `|| true`, so a hub outage never blocks LAPI startup.
The files land on `crowdsec-db-pvc` and persist across restarts; later starts
refresh missing or stale data (the hub downloader keeps a 7-day shelf life).

**Agents — an emptyDir data volume.** Add a `crowdsec-data` emptyDir and mount
it at `/var/lib/crowdsec/data` through `agent.extraVolumes` and
`agent.extraVolumeMounts`. The image's `docker_start.sh` sees the mounted data
directory and runs `cscli hub upgrade || true` at start, after which it installs
the agent collections. The emptyDir is re-populated on each pod start; no host
path or extra claim is added.

**Resources and memory.** The init container gets requests (10m CPU, 64Mi
memory) and limits (256Mi memory) so it obeys the chart convention. The LAPI
and agent limits stay at 512Mi pending a live measurement after sync; the
two GeoIP files are loaded once per engine (~70 MB each by upstream estimate).

**Documentation.** Rewrite the runbook's accepted-gap section
`docs/runbooks/crowdsec.md` to describe the hub data, where it is persisted,
how it is refreshed at start, the non-blocking failure path, and how to tell
data is present (no missing-file log lines; GeoIP fields in `cscli alerts
list -o json`). Correct the `bot_detection` metric statement where it claimed
the flag tracks the data.

## Verification

- `hack/tests/test_crowdsec_chart.py` pins the init container (mounts, image,
  shell `|| true` failure path, resources), the agent emptyDir mount, and keeps
  the host log mounts narrow and read-only; `hack/check-all.sh` passes.
- After sync: LAPI and agent start logs name no missing GeoLite2 / crawler /
  CDN files; `cs_features{feature="bot_detection"}` remains 0 on LAPI and
  agents by design (see above); a local alert carries country/city/ASN in
  `cscli alerts list -o json`; a Cloudflare/crawler probe is not banned.
- Pod memory stays within the existing 512Mi limits; the data files survive a
  LAPI pod restart; `hack/check-all.sh` passes.

## Rejected alternatives

- A CronJob refreshing the claims would update files without the running
  processes reloading them; the data has to be in place before a start, so
  the start is the refresh point.
- An init container allowed to fail would turn a hub outage into a LAPI outage;
  the `|| true` and timeout keep failure local to the data refresh.
- A hostPath or per-node claim for the agents would add writable host state for
  files that are regenerable and node-specific; an emptyDir is the data volume
  the image's own entrypoint recognises.
