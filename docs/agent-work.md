# Agent work: this repository's plans and specs

> **In one line.** `docs/superpowers/` holds this repository's designs and plans, written by agents
> for agents; what a spec and a plan are, and how to read one, is a convention and lives in the
> handbook, so this page indexes them by theme and carries nothing else.
>
> **Use it when** you are looking for the argument behind a chart that looks odd, or wondering why a
> past decision was made · **Verified** 2026-12-15 · **Kind:** reference
>
> **Sources** `docs/superpowers/` in this repository

## What this page is, and what it is not

[How to read a plan](https://docs.kub.internal/handbook/sessions/plans/) carries the convention: what
a spec argues and a plan executes, the fixed block a plan opens with, where the paths sit and why they
do not move, and the rule that a tick means planned and executed by an agent rather than done. It holds
there rather than here because it is true in every repository, and this page is not a second copy of it.

What is local is the indexing. A new plan or design gets one row on this page when it is written, and
that row is the whole of its maintenance here. The rows are grouped by theme rather than by date,
because that is how someone looking for the argument behind a chart or a decision arrives at one.

An index is read with the files in front of you, which is why it did not move up: the handbook would
be a list of another repository's plans, drifting on every one of them.

## Stabilisation programme

The rebuild after the 2026 storage failure. The design is the argument; the programme index sequences
the workstreams and hands each to its own plan.

| Document | What it settled | Date |
|---|---|---|
| [Stabilisation and rebuild design](superpowers/specs/2026-11-10-homelab-stabilisation-design.md) | why the cluster is rebuilt, not patched: what failed, the constraints, the order | 2026-11-10 |
| [Rebuild programme index](superpowers/plans/2026-11-10-homelab-programme-index.md) | how the workstreams are sequenced so each is planned, executed and verified alone | 2026-11-10 |
| [Longhorn cleanup](superpowers/plans/2026-11-10-w0-cleanup.md) | removing the dead storage layer; the held data is abandoned by decision | 2026-11-10 |
| [Platform upgrades](superpowers/plans/2026-11-11-w5-platform.md) | K3s and Traefik off the bundled versions, rehearsed, certificate kept | 2026-11-11 |
| [Shared PostgreSQL design](superpowers/specs/2026-11-13-postgresql-design.md) | one instance for every application, and no database created ahead of need | 2026-11-13 |
| [PostgreSQL W2](superpowers/plans/2026-11-13-postgresql-w2.md) | the dead Bitnami instance and broken pgAdmin replaced by an owned chart on `local-path`, a network policy and nightly dumps | 2026-11-13 |

## Media charts

One chart per application, rebuilt to the contract in [Chart notes](reference/chart-notes.md) and the
shape of `autobrr` or `prowlarr`. The design argues for that app's divergences.

| Application or feature | What it settled | Plan | Design |
|---|---|---|---|
| cross-seed | the image's real needs: read-only config, torrents, liveness only, no route | [Plan](superpowers/plans/2026-11-12-cross-seed-chart-refactor.md) | [Design](superpowers/specs/2026-11-12-cross-seed-chart-refactor-design.md) |
| sonarr | both instances on the contract, measured memory, exporter port fixed | [Plan](superpowers/plans/2026-11-12-sonarr-chart-refactor.md) | [Design](superpowers/specs/2026-11-12-sonarr-chart-refactor-design.md) |
| radarr | the `prowlarr` shape, and `radarr-anime` off root | [Plan](superpowers/plans/2026-11-12-radarr-chart-refactor.md) | [Design](superpowers/specs/2026-11-12-radarr-chart-refactor-design.md) |
| bazarr | the stalled remote chart replaced, exporter wired but off | [Plan](superpowers/plans/2026-11-13-bazarr-chart-refactor.md) | [Design](superpowers/specs/2026-11-13-bazarr-chart-refactor-design.md) |
| lidarr | a claim it owns, metrics exported, LAN-only route kept | [Plan](superpowers/plans/2026-11-13-lidarr-chart-refactor.md) | [Design](superpowers/specs/2026-11-13-lidarr-chart-refactor-design.md) |
| maintainerr | a claim the chart creates, LAN only, honest probes | [Plan](superpowers/plans/2026-11-13-maintainerr-chart-refactor.md) | [Design](superpowers/specs/2026-11-13-maintainerr-chart-refactor-design.md) |
| recyclarr | the scaffold turned into a contract CronJob | [Plan](superpowers/plans/2026-11-13-recyclarr-chart-refactor.md) | [Design](superpowers/specs/2026-11-13-recyclarr-chart-refactor-design.md) |
| seerr | the public-route shape: redirect, headers, rate limit, TLS | [Plan](superpowers/plans/2026-11-13-seerr-chart-refactor.md) | [Design](superpowers/specs/2026-11-13-seerr-chart-refactor-design.md) |
| tautulli | a config claim it actually owns, LAN only | [Plan](superpowers/plans/2026-11-13-tautulli-chart-refactor.md) | [Design](superpowers/specs/2026-11-13-tautulli-chart-refactor-design.md) |
| unpackerr | a new image, API keys out of git and read from Secrets | [Plan](superpowers/plans/2026-11-13-unpackerr-chart-refactor.md) | [Design](superpowers/specs/2026-11-13-unpackerr-chart-refactor-design.md) |
| media dashboard | a Grafana screen for what the stack is doing and where it sticks | [Plan](superpowers/plans/2026-11-13-media-dashboard.md) | [Design](superpowers/specs/2026-11-13-media-dashboard-design.md) |
| books library | Calibre desktop out, Calibre-Web Automated in, Kavita rebuilt | [Plan](superpowers/plans/2026-11-13-books-library.md) | [Design](superpowers/specs/2026-11-13-books-library-design.md) |
| qBittorrent VueTorrent installer | the installer repairs what it installs — verified tree, preference, cached zip — instead of a new image | [Plan](superpowers/plans/2026-11-20-qbittorrent-vuetorrent-install-repair.md) | [Design](superpowers/specs/2026-11-20-qbittorrent-vuetorrent-install-repair-design.md) |

The running pipeline is [Media](how-it-works/media.md).

## Identity

One login service replaces the per-application logins. The phases are ordered: the instance is
repaired before any application is told to trust it, the sign-in sources come next, and the
applications follow one at a time.

| Document | What it settled | Date |
|---|---|---|
| [Authentik SSO design](superpowers/specs/2026-11-14-authentik-sso-design.md) | the programme as three phases, and why repair precedes sources and sources precede applications | 2026-11-14 |
| [Authentik phase 1 — repave the instance](superpowers/plans/2026-11-14-authentik-phase1-repave.md) | the instance on a current chart, configuration applied from blueprints in git, a valid certificate | 2026-11-14 |
| [Authentik phase 2 — Discord and Plex](superpowers/plans/2026-11-14-authentik-phase2-sources.md) | Discord guild membership and Plex shares as the two ways in, both landing in one group | 2026-11-14 |
| [Authentik phase 3 — four applications](superpowers/plans/2026-11-14-authentik-phase3-apps.md) | Argo CD, Grafana, pgAdmin and Kavita on OIDC, one provider and one binding per application | 2026-11-14 |
| [Authentik in front of the media tools](superpowers/specs/2026-11-14-media-tools-authentik-design.md) | what to do where native OIDC does not exist: one gate in front of nine tools, their own logins switched off | 2026-11-14 |
| [Media tools behind authentik](superpowers/plans/2026-11-14-media-tools-authentik.md) | the gate applied one tool at a time, starting with Sonarr, with the UIs left to the operator | 2026-11-14 |
| [SSO access model design](superpowers/specs/2026-11-14-sso-access-model-design.md) | three levels — admin, user, guest — bound to groups, replacing a single access policy, plus optional MFA | 2026-11-14 |
| [SSO access model](superpowers/plans/2026-11-14-sso-access-model.md) | the bindings, FileBrowser's folder scopes, and where MFA actually applies | 2026-11-14 |
| [FileBrowser in its own namespace](superpowers/specs/2026-11-14-filebrowser-namespace-design.md) | why a media server with its own login does not belong in the media-stack namespace | 2026-11-14 |
| [FileBrowser namespace move](superpowers/plans/2026-11-14-filebrowser-namespace.md) | the move itself: wrapper chart, fresh config claims, the same three NFS exports, its own login | 2026-11-14 |
| [Dashy repair design](superpowers/specs/2026-11-18-dashy-repair-design.md) | the start page served from a config committed to git, behind the forward-auth gate, admins only | 2026-11-18 |
| [Dashy repair](superpowers/plans/2026-11-18-dashy-repair.md) | the config in a Secret the upstream chart mounts, three routers on the internal host, the provider bound to admins | 2026-11-18 |
| [Dashy on a public address design](superpowers/specs/2026-11-19-dashy-public-design.md) | one public door at `dashy.ashudev.com`; the two internal names become redirects to it | 2026-11-19 |
| [Dashy on a public address](superpowers/plans/2026-11-19-dashy-public.md) | the route moved, the redirects written, the gate and its admin binding kept | 2026-11-19 |
| [FileBrowser Quantum design](superpowers/specs/2026-11-19-filebrowser-quantum-design.md) | the archived upstream replaced: native OIDC, no password form, an editor scoped to the creator folder, public single-file share links | 2026-11-19 |
| [FileBrowser Quantum](superpowers/plans/2026-11-19-filebrowser-quantum.md) | the replacement itself, with the superseded "authentik deferred" decision retired | 2026-11-19 |
| [FreshRSS feed set design](superpowers/specs/2026-11-19-freshrss-feeds-design.md) | the approved feed list as a versioned source, so the instance can be rebuilt from git | 2026-11-19 |
| [FreshRSS feed set](superpowers/plans/2026-11-19-freshrss-feeds.md) | the feed set loaded from that list, with a drift check | 2026-11-19 |
| [FreshRSS OIDC design](superpowers/specs/2026-11-19-freshrss-oidc-design.md) | one sign-in: authentik's OIDC flow replaces the local password form | 2026-11-19 |
| [FreshRSS OIDC](superpowers/plans/2026-11-19-freshrss-oidc.md) | the provider, the binding and the app's own OIDC settings | 2026-11-19 |
| [FileBrowser pins its node design](superpowers/specs/2026-11-20-filebrowser-local-chart-design.md) | a local chart because the upstream renders no node selector, so the pod ran on `nuc0` by luck | 2026-11-20 |
| [FileBrowser local chart](superpowers/plans/2026-11-20-filebrowser-local-chart.md) | the dependency replaced by a chart that pins the pod to `nuc0` | 2026-11-20 |
| [Syncthing behind the gate design](superpowers/specs/2026-11-19-syncthing-authentik-gate-design.md) | the forward-auth gate bound to admins, so Syncthing's own GUI login can go | 2026-11-19 |
| [Syncthing behind the gate](superpowers/plans/2026-11-19-syncthing-authentik-gate.md) | the middleware, the provider and the binding, so the operator can then delete Syncthing's own login | 2026-11-19 |
| [The Lounge LDAP design](superpowers/specs/2026-11-20-thelounge-ldap-design.md) | an authentik LDAP provider replaces the shared gate, so each person signs in as themselves instead of typing a second local password | 2026-11-20 |
| [The Lounge LDAP](superpowers/plans/2026-11-20-thelounge-ldap.md) | the provider, the small LDAP outpost and the binding | 2026-11-20 |

The rule this programme follows — native OIDC first, proxy auth where the application is built for
it, the forward-auth middleware last — is in [Who gets in](how-it-works/identity.md).

## Observability

Prometheus, Grafana and Loki as owned wrapper charts, then the rules and the dashboards that make
them worth reading. An alert that cannot fire and a panel that flatters are both defects, and the
plans below treat them that way.

| Document | What it settled | Date |
|---|---|---|
| [Observability stack design](superpowers/specs/2026-11-12-observability-stack-design.md) | why four wrapper charts on pinned upstream versions, and why every piece sits on `nas` | 2026-11-12 |
| [Observability stack](superpowers/plans/2026-11-12-observability-stack.md) | the two hand-edited charts and the never-deployed Loki directory replaced by one chart per component | 2026-11-12 |
| [Alerting redesign](superpowers/specs/2026-11-12-alerting-design.md) | a rule set where several rules could not fire, and what is worth waking someone for | 2026-11-12 |
| [Dashboards overhaul](superpowers/plans/2026-11-12-dashboards-overhaul.md) | the five dashboards made honest and quick to debug from, every query validated before its panel counted | 2026-11-12 |
| [Showcase dashboard design](superpowers/specs/2026-11-12-showcase-dashboard-design.md) | one screen that explains the lab to someone who has never seen a server, without flattering it | 2026-11-12 |
| [Grafana alert links (design)](superpowers/specs/2026-11-12-grafana-alert-link-base-url.md) | every absolute URL derives from `root_url`, so one unset key pointed every Source and Silence link at the reader's own device | 2026-11-12 |
| [Grafana alert link base URL (plan)](superpowers/plans/2026-11-12-grafana-alert-link-base-url.md) | the fix: `root_url` and `domain` set in the wrapper chart, nothing else touched | 2026-11-12 |
| [Observability after the media chart repairs](superpowers/plans/2026-11-13-observability-post-repair.md) | the four findings the rebuilt charts exposed: a temperature alert never verified, no workload-down rule, a DNS gap, app-side misconfiguration | 2026-11-13 |
| [Vulnerability alerting](superpowers/specs/2026-11-14-vulnerability-alerting-design.md) | what the data can and cannot support for a severity warning, deferred with the two approaches that survived | 2026-11-14 |
| [Observability load review](superpowers/specs/2026-11-18-observability-load-review-design.md) | Prometheus holding 1.46 GiB on a disk at 0 % SMART life because nothing ever asked which series a panel reads | 2026-11-18 |
| [Observability load — stage 1](superpowers/plans/2026-11-18-observability-load-stage-1.md) | 66,471 series dropped, none of which a panel or a rule reads, with no panel or rule changed | 2026-11-18 |
| [Cloud services observability design](superpowers/specs/2026-11-20-cloud-services-observability-design.md) | the public names, their DNS records and their certificates probed from inside the cluster, and OVH billing alerts at €20 | 2026-11-20 |
| [Cloud services observability](superpowers/plans/2026-11-20-cloud-services-observability.md) | the probes, the existing Grafana route and the billing alerts, including the €50 one the provider refused | 2026-11-20 |
| [Argo CD generation failing design](superpowers/specs/2026-11-22-argocd-generation-alert-design.md) | the routine `missing in charts/` line is not a failure; a real `ComparisonError` is, and nothing saw it | 2026-11-22 |
| [Argo CD generation failing](superpowers/plans/2026-11-22-argocd-generation-alert.md) | Argo CD's three components in Prometheus, and one rule on the `ComparisonError` condition | 2026-11-22 |
| [GPU allocatable drops to 0 design](superpowers/specs/2026-11-22-gpu-validator-markers-design.md) | the state made visible within about fifteen minutes and the recovery findable from the alert, when a `streaming` restart silently stops advertising the GPU | 2026-11-22 |
| [GPU allocatable alert](superpowers/plans/2026-11-22-gpu-allocatable-alert.md) | the rule, the two runbooks and the alert's link to them | 2026-11-22 |
| [Loki forward-auth](superpowers/plans/2026-11-22-loki-forwardauth.md) | the log query API behind the gate on the internal TLS, so a LAN client without a session is redirected | 2026-11-22 |
| [Pi-hole rate-limit alert design](superpowers/specs/2026-12-09-pihole-rate-limit-alert-design.md) | a client refused for forty minutes that only the operator noticed, because Pi-hole's own query summary cannot see the event | 2026-12-09 |
| [Pi-hole rate-limit alert](superpowers/plans/2026-12-09-pihole-rate-limit-alert.md) | the rate-limit lines shipped to Loki, and a rule naming the client and the Pi | 2026-12-09 |
| [Pi-hole per-client rate limit](superpowers/plans/2026-12-10-pihole-rate-limit-raise.md) | the 1000/60 s default raised to 10000/60 s on both Pis, so a burst is delayed rather than deadlocked | 2026-12-10 |
| [Pi-hole liveness alert](superpowers/plans/2026-12-10-pihole-liveness-alert.md) | an alarm when either edge Pi-hole stops answering DNS, or the exporter can no longer read it, naming the Pi | 2026-12-10 |
| [Renovate token expiry alert](superpowers/plans/2026-12-10-renovate-token-expiry-alert.md) | a warning a month before the GitHub token behind Renovate expires, so the nightly pull requests do not stop on a 401 | 2026-12-10 |
| [Pi-hole client rate design](superpowers/specs/2026-12-11-pihole-client-rate-design.md) | the only per-client rate is in FTL's query database; a textfile metric from it, not a new exporter or Loki's query history | 2026-12-11 |
| [Pi-hole client rate](superpowers/plans/2026-12-11-pihole-client-rate.md) | a minute oneshot counting each client into the node-exporter textfile, a Network panel and a warning at half the limit | 2026-12-11 |

That table has one exception to the naming rule above: the design for the Grafana alert links is
`specs/2026-11-12-grafana-alert-link-base-url.md` with no `-design` suffix, so design and plan share
a filename under two folders. Those two rows say `(design)` and `(plan)` for that reason.

The live stack and its known holes are [Observability conventions](observability-conventions.md).

## Media stack security

The router forwards 80 and 443 to the cluster and Traefik routes on the `Host` header alone, so a
route without a gate answers the internet whether or not its name resolves publicly. Phase 0 closed
the door; the phases behind it are argued and unbuilt.

| Document | What it settled | Date |
|---|---|---|
| [Media stack security design](superpowers/specs/2026-11-14-media-stack-security-design.md) | what the media-stack namespace exposes, the phases that close it, and the order they go in | 2026-11-14 |
| [Media stack security — Phase 0](superpowers/plans/2026-11-14-media-stack-security-phase0.md) | one lan-only middleware on every non-public route, and a checker that fails a route that forgets it | 2026-11-14 |

The enforced rule is [Routes](reference/routes.md): the gate column, not the address, decides who
gets in.

## Security detection

The door closed, the next question is who is knocking. The detection engine is CrowdSec, the bans
land at the host firewall, and one screen and one set of alerts report what it sees.

| Document | What it settled | Date |
|---|---|---|
| [Security detection design](superpowers/specs/2026-11-25-security-detection-design.md) | CrowdSec as the detection engine, bans applied at the host firewall, one dashboard that says how bad it is, and an alert when any part stops working | 2026-11-25 |
| [Security detection](superpowers/plans/2026-11-25-security-detection.md) | the build: the agent and its bouncers, the dashboard, and the alerts that watch the stack itself | 2026-11-25 |
| [CrowdSec Web UI](superpowers/plans/2026-11-25-crowdsec-web-ui.md) | a second, Grafana-independent view of the LAPI's decisions, behind OIDC at `crowdsec.kub.local` | 2026-11-25 |
| [CrowdSec coverage design](superpowers/specs/2026-11-27-crowdsec-coverage-design.md) | the three gaps the live stack left: the central blocklist, authentik's sign-in failures, and an application firewall | 2026-11-27 |
| [CrowdSec CAPI](superpowers/plans/2026-11-27-crowdsec-capi.md) | the community blocklist in front of a request, without a decision ever reaching a LAN or WireGuard address | 2026-11-27 |
| [CrowdSec AppSec](superpowers/plans/2026-12-02-crowdsec-appsec.md) | the application firewall out of band, only on the sign-in route, a benign sign-in unchanged and a probe alerting without blocking | 2026-12-02 |
| [CrowdSec and authentik brute force](superpowers/plans/2026-12-02-crowdsec-authentik-brute-force.md) | a failed sign-in from a public address becomes a decision, read on the node that writes the line | 2026-12-02 |
| [CrowdSec centralized allowlists design](superpowers/specs/2026-12-11-crowdsec-centralized-allowlists-design.md) | the deprecated CAPI whitelist file replaced by a database allowlist, with the address list still recorded in git | 2026-12-11 |
| [CrowdSec centralized allowlists](superpowers/plans/2026-12-11-crowdsec-centralized-allowlists.md) | the `homelab-lan` allowlist created through `cscli`, the chart file and key gone, and a test pinning the eight values | 2026-12-11 |
| [CrowdSec CAPI LAN guard](superpowers/plans/2026-12-12-crowdsec-capi-lan-guard.md) | a Prometheus gauge for guarded decisions and the allowlist count, and a critical rule when the guard is wrong or the list is gone | 2026-12-12 |
| [CrowdSec hub data design](superpowers/specs/2026-12-15-crowdsec-hub-data-design.md) | GeoIP and bot-list files the hub items already expect, fetched by `cscli hub upgrade` instead of a new script or image | 2026-12-15 |
| [CrowdSec hub data](superpowers/plans/2026-12-15-crowdsec-hub-data.md) | a non-blocking LAPI init container and an agent `emptyDir` so the official hub data lands on both | 2026-12-15 |

## Platform, GitOps and Traefik

The things the cluster runs on, moved into git and made watchable: the GitOps controller, the GPU
operator, the router, and the checks that keep a chart honest.

| Application or feature | What it settled | Plan | Design |
|---|---|---|---|
| Argo CD | the cluster's own GitOps controller under the GitOps it runs: a wrapper chart, an Application beside the others, the hand-run release retired, the recovery written | [Plan](superpowers/plans/2026-11-19-argocd-self-managed.md) | [Design](superpowers/specs/2026-11-19-argocd-self-managed-design.md) |
| NVIDIA GPU operator | the hand-installed operator into a pinned wrapper chart and an Application, the host driver the only remaining hand step | [Plan](superpowers/plans/2026-11-20-gpu-operator-gitops.md) | [Design](superpowers/specs/2026-11-20-gpu-operator-gitops-design.md) |
| Traefik ownership | the router out of K3s's ownership, at the version serving traffic, with every hand-made setting captured in git | [Plan](superpowers/plans/2026-11-21-traefik-ownership.md) | [Design](superpowers/specs/2026-11-21-traefik-ownership-design.md) |
| Traefik stability | the correctness and hygiene gaps an audit found, closed before the v3 upgrade, plus the dashboard and metrics it lacked | [Plan](superpowers/plans/2026-11-21-traefik-stability.md) | [Design](superpowers/specs/2026-11-21-traefik-stability-design.md) |
| Traefik under Argo CD | a manual-sync Application that adopts the live objects in place, and the way out recorded | [Plan](superpowers/plans/2026-11-23-traefik-under-argocd.md) | [Design](superpowers/specs/2026-11-23-traefik-under-argocd-design.md) |
| Traefik certificates | fifteen Let's Encrypt orders cut to two — a DNS-01 wildcard and a SAN pair — with nothing else changed | [Plan](superpowers/plans/2026-11-22-traefik-acme-wildcard.md) | [Design](superpowers/specs/2026-11-22-traefik-acme-wildcard-design.md) |
| Traefik access log | a per-request record without the URL or the client address, so a 502 or a slow route is findable without copying credentials into Loki | [Plan](superpowers/plans/2026-11-22-traefik-access-log.md) | [Design](superpowers/specs/2026-11-22-traefik-access-log-design.md) |
| Config-key check | a checker that fails a rendered config key the pinned dependency's own `values.yaml` does not declare | [Plan](superpowers/plans/2026-11-20-config-key-check.md) | [Design](superpowers/specs/2026-11-20-config-key-check-design.md) |
| NFS provisioner | nine uneven chart directories for eight exports replaced by one wrapper chart, eight values files and every live name kept | [Plan](superpowers/plans/2026-11-19-nfs-provisioner-refactor.md) | [Design](superpowers/specs/2026-11-19-nfs-provisioner-refactor-design.md) |
| `node-type` label | the label off the nodes, no chart asking for it, and the pages describing what actually happened | [Plan](superpowers/plans/2026-11-22-node-type-label-removal.md) | [Design](superpowers/specs/2026-11-22-node-type-label-removal-design.md) |
| Chart contract check | requirements 9 and 13 enforced on every rendered chart's own templates: standard labels, and a readiness probe on a different handler | [Plan](superpowers/plans/2026-12-15-chart-contract-check.md) | [Design](superpowers/specs/2026-12-15-chart-contract-check-design.md) |
| Traefik provider watch | a synthetic reload canary and one rule that names a router whose provider has stopped delivering | [Plan](superpowers/plans/2026-12-11-traefik-provider-watch.md) | [Design](superpowers/specs/2026-12-11-traefik-provider-watch-design.md) |

## Hosts, network and edge

The six machines, the two switches and the two edge Pis: their state declared in git, a rebuild a
command rather than a memory, and a change to the network armed with its own undo.

| Application or feature | What it settled | Plan | Design |
|---|---|---|---|
| Hosts | every machine clean, known-good and upgrade-ready, its configuration declared so a rebuild is a command | [Plan](superpowers/plans/2026-11-24-hosts-stabilise.md) | [Design](superpowers/specs/2026-11-24-hosts-stabilise-and-ubuntu-upgrade-design.md) |
| Declared host access | the SSH keys that may log in to the hosts a value in `group_vars`, so adopting a laptop is one added line | [Plan](superpowers/plans/2026-11-25-declared-host-access.md) | [Design](superpowers/specs/2026-11-25-declared-host-access-design.md) |
| Network state collector | a read-only collector that prints the switches' configuration as one Markdown page a person can commit | [Plan](superpowers/plans/2026-11-24-network-state-collector.md) | [Design](superpowers/specs/2026-11-24-network-state-collector-design.md) |
| Edge DNS parity | one rendered Pi-hole settings file, each host resolving through Pi-hole, `rbp0` the source of truth | [Plan](superpowers/plans/2026-11-25-edge-dns-parity.md) | [Design](superpowers/specs/2026-11-25-edge-dns-parity-design.md) |
| Edge compose | the two per-host compose files replaced by one template rendered per host | [Plan](superpowers/plans/2026-11-25-pi-compose-refactor.md) | [Design](superpowers/specs/2026-11-25-pi-compose-refactor-design.md) |
| Edge Docker engine | `hosts-pi.sh setup` installs and pins the engine and the Compose plugin, so a reflash stops being a memory | [Plan](superpowers/plans/2026-11-25-pi-docker-engine.md) | [Design](superpowers/specs/2026-11-25-pi-docker-engine-design.md) |
| Edge VPN failover | one WireGuard client config survives either Pi, behind one address keepalived moves | [Plan](superpowers/plans/2026-11-27-edge-vpn-failover.md) | [Design](superpowers/specs/2026-11-26-edge-vpn-failover-design.md) |
| Switch change revert | one configuration change onto a switch, with an undo armed on the device before the change lands | [Plan](superpowers/plans/2026-11-25-switch-change-revert.md) | [Design](superpowers/specs/2026-11-25-switch-change-revert-design.md) |
| Switch change gate | the change carried as `netcfg` through one root-owned wrapper, and an undo that can match its own object | [Plan](superpowers/plans/2026-11-25-switch-change-gate.md) | [Design](superpowers/specs/2026-11-25-switch-change-gate-design.md) |
| Internal zone | every internal name answers as `*.kub.internal` from the LAN, while saved `*.kub.local` URLs still resolve | [Plan](superpowers/plans/2026-11-27-internal-zone-kub-internal.md) | [Design](superpowers/specs/2026-11-27-internal-zone-kub-internal-design.md) |
| Edge DNS LAN probe | a second question per Pi, so a public-name failure is named as the recursor and a LAN-name failure as the Pi's own answers | [Plan](superpowers/plans/2026-12-10-edge-dns-lan-probe.md) | — |
| Edge Pi automation account | the `ansible` account and its passwordless sudo grant owned by the script, so its claim and the hosts agree | [Plan](superpowers/plans/2026-12-10-edge-pi-automation-sudoers.md) | [Design](superpowers/specs/2026-12-10-edge-pi-automation-sudoers-design.md) |
| Pi-hole panel certificate | the two leaves also vouch for `pi.hole`, so neither panel reports a name mismatch | [Plan](superpowers/plans/2026-12-10-pihole-panel-cert-name.md) | [Design](superpowers/specs/2026-12-10-pihole-panel-cert-name-design.md) |
| Pi-hole panel exposure | the admin panel on HTTPS only, on the LAN, the tunnel and the panel network, with plain port 80 closed | [Plan](superpowers/plans/2026-12-10-pihole-panel-exposure.md) | — |
| Pi-hole parity file | the panels compared with the rendered settings file and with `/api/domains`, not only with each other | [Plan](superpowers/plans/2026-12-10-pihole-parity-file.md) | — |
| Pi-hole settings reconcile | the thirteen differences the parity check found settled on the panels and in git | [Plan](superpowers/plans/2026-12-10-pihole-settings-reconcile.md) | — |

## Backups and restore

Every stateful claim, every database, the etcd and the edge Pis' own state leave nightly, to two
providers, and a drill proves they come back.

| Application or feature | What it settled | Plan | Design |
|---|---|---|---|
| Backups | every stateful claim, PostgreSQL and etcd nightly to one OVH bucket, with a Grafana page, one stale-stream alert, tested restores and a coverage matrix | [Plan](superpowers/plans/2026-11-20-backups.md) | [Design](superpowers/specs/2026-11-20-backups-design.md) |
| Second copy at Scaleway | four `restic copy` runs into `fr-par`, so losing the OVH account, one bucket or one region no longer loses every copy | [Plan](superpowers/plans/2026-12-09-backup-scaleway-mirror.md) | [Design](superpowers/specs/2026-12-09-backup-scaleway-mirror-design.md) |
| Edge Pi backups | each Pi's own state straight to the bucket, the dead 04:00 cron retired, and the verifier failing when either stream goes thin | [Plan](superpowers/plans/2026-11-26-edge-pi-backups.md) | [Design](superpowers/specs/2026-11-26-edge-pi-backups-design.md) |
| Restore drill overdue | a rule that fails the manual habit loudly when the newest recorded drill is more than 90 days old | [Plan](superpowers/plans/2026-11-22-restore-drill-alert.md) | [Design](superpowers/specs/2026-11-22-restore-drill-alert-design.md) |
| Edge backup observability | the Pis' backup state as metrics and its journal in Loki, so a stopped stream is named on its card and readable without SSH | [Plan](superpowers/plans/2026-11-29-edge-backup-observability.md) | [Design](superpowers/specs/2026-11-29-edge-backup-observability-design.md) |
| SnapRAID parity stale | a rule for a sync more than 7 days old, because the parity date read 2024-02-10 | [Plan](superpowers/plans/2026-11-25-snapraid-parity-alert.md) | [Design](superpowers/specs/2026-11-25-snapraid-parity-alert-design.md) |
| Drive alerts | a worn drive asks to be replaced once and stays quiet; a failing one pages hourly; every routed notification becomes a card | [Plan](superpowers/plans/2026-11-25-drive-alert-lifecycle.md) | [Design](superpowers/specs/2026-11-25-drive-alert-lifecycle-design.md) |

## Board and docs

Where task state lives, where the knowledge lives, and the join between them: a board that is the
state, a site that is the reading, and alerts that become a queue instead of a scrolling message.

| Document | What it settled | Date |
|---|---|---|
| [Agent work tracking and one documentation site](superpowers/specs/2026-11-15-agent-work-tracking-and-docs-site-design.md) | the board as the single place task state lives, and one site rendering every repository's docs | 2026-11-15 |
| [Documentation site](superpowers/plans/2026-11-15-docs-site.md) | one internal hostname rebuilt within a minute of a merge, no commit to maintain, no CI minute spent | 2026-11-15 |
| [Vikunja task board](superpowers/plans/2026-11-15-vikunja-board.md) | Vikunja on the shared PostgreSQL, agents reaching it over its own MCP endpoint | 2026-11-15 |
| [The board workflow design](superpowers/specs/2026-11-16-board-workflow-design.md) | what a ticket is, which columns may hold a card, and the wording that goes on it | 2026-11-16 |
| [The board workflow](superpowers/plans/2026-11-16-board-workflow.md) | six columns, the existing tickets and merged pull requests filed correctly, and a protocol that keeps them there | 2026-11-16 |
| [Grafana alerts to the board](superpowers/specs/2026-11-16-alerts-to-board-design.md) | an alert as a queue item somebody looked at, rather than a message that wakes the same person forty times | 2026-11-16 |
| [Documentation for the operator design](superpowers/specs/2026-11-17-docs-for-the-operator-design.md) | the three jobs the documentation does for one reader, and the site shape that serves them | 2026-11-17 |
| [Documentation for the operator](superpowers/plans/2026-11-17-docs-for-the-operator.md) | the seven-tab site built in four pull requests, each merged before the next starts | 2026-11-17 |
| [Documentation rules design](superpowers/specs/2026-11-22-documentation-rules-design.md) | four page kinds, one home per fact, generated pages, and the two incident sections that needed a rule | 2026-11-22 |
| [Documentation rules](superpowers/plans/2026-11-22-documentation-rules.md) | the rules made mechanical, with the checks that enforce them | 2026-11-22 |
| [Agent shells read-only design](superpowers/specs/2026-11-23-agent-shells-read-only-design.md) | every shell an agent starts reaches the cluster as the read-only account, not the operator's `system:admin` | 2026-11-23 |
| [Agent shells read-only](superpowers/plans/2026-11-23-agent-shells-read-only.md) | the wrapper's default kubeconfig and the record of the choice | 2026-11-23 |
| [Alert relay column gate design](superpowers/specs/2026-11-25-alert-relay-column-gate-design.md) | a card opens only when a firing is new work, and a repeat, a resolve or a held card writes nothing | 2026-11-25 |
| [Alert relay column gate](superpowers/plans/2026-11-25-alert-relay-column-gate.md) | the relay reading the card's column before it writes | 2026-11-25 |
| [Alert lifecycle design](superpowers/specs/2026-11-25-alert-lifecycle-enforcement-design.md) | who moves an alert card and what moves it: to Doing once it has spawned fix cards, to Validation when they land | 2026-11-25 |
| [Alert lifecycle](superpowers/plans/2026-11-25-alert-lifecycle-enforcement.md) | the gate that moves the card on those two conditions | 2026-11-25 |
| [Authenticating the relay design](superpowers/specs/2026-12-10-alert-relay-post-auth-design.md) | `POST /alert` answered only to a caller with the configured bearer, because a forged delivery is a phishing card | 2026-12-10 |
| [Authenticating the relay](superpowers/plans/2026-12-10-alert-relay-post-auth.md) | the bearer check in front of `handle()`, and the failure it returns otherwise | 2026-12-10 |

The board the plans are read beside is
[The board and worktrees](https://docs.kub.internal/handbook/sessions/board-and-worktrees/), the long
form of the contract every session reads.

## Site publishing

The public site and the docs site: what serves them, and the build that publishes each branch.

| Application or feature | What it settled | Plan | Design |
|---|---|---|---|
| ashudev.com hosting | the site served by nginx in the cluster from the same `gh-pages` bytes, `www` redirecting, the apex records moved off GitHub | [Plan](superpowers/plans/2026-11-20-ashudev-site-hosting.md) | [Design](superpowers/specs/2026-11-20-ashudev-site-hosting-design.md) |
| Plan run layout | a repository's second branch publishes both sites, instead of skipping the one it already had and moving its site aside | [Plan](superpowers/plans/2026-12-01-plan-run-layout.md) | [Design](superpowers/specs/2026-12-01-plan-run-layout-design.md) |
| Docs-site build uid | the build runs as one unprivileged uid with a single root `chown`, so the process parsing untrusted files is not root | [Plan](superpowers/plans/2026-12-10-docs-site-build-uid.md) | [Design](superpowers/specs/2026-12-10-docs-site-build-uid-design.md) |
| Docs-site read-only token | the builder refuses a GitHub token that can write, and the runbook proves one is read-only before it is installed | [Plan](superpowers/plans/2026-12-10-docs-site-read-only-token.md) | [Design](superpowers/specs/2026-12-10-docs-site-read-only-token-design.md) |

## One-offs

Plans that are neither a programme nor a chart refactor.

| Document | What it settled | Date |
|---|---|---|
| [AshuLab logo](superpowers/plans/2026-11-14-ashulab-logo.md) | the mark as a hand-drawn vector master — rasters to choose, SVG to keep — crisp at 32 px and safe under Discord's circular crop | 2026-11-14 |

## The count

**190 documents** — 103 plans and 87 designs — each linked exactly once. Counted against
`docs/superpowers/` on 2026-12-15.
