# AGENTS.md

Operating notes for AI agents working in this repo. Read this before changing anything.
Everything below was derived from the repo; items marked **[verify]** need cluster access.

> **Read this first.** The cluster is mid-rebuild, and the authoritative documents are in
> [`docs/`](docs/README.md) — audit, design, programme index and per-workstream plans. If this file
> disagrees with them, they win. `TODO.MD` and `REBUILD.md` were deleted on 2026-11-11 because they
> described a plan that no longer matched the cluster.

Lenses: chart, remote

## 1. What this repo is

A single K3s homelab managed by ArgoCD (GitOps) plus Ansible for host prep.

- GitOps branch: `develop` (every Application pins `targetRevision: develop` for this repository's
  sources; the legacy remote-chart Application `local-path` also pins its upstream chart at `master`).
- ArgoCD `Application` objects live in `cluster/argocd/projects/**/*.yaml`, plus the root application
  at `cluster/argocd/argocd-root.yaml`. The old `calibre` Application and its chart were retired once
  Calibre-Web Automated had the collection.
- Hand-maintained Helm charts live under `cluster/helm/` (local charts and wrapper charts around
  upstream dependencies). Count them from the tree, never from prose.
- CI runs in Woodpecker only (`.woodpecker.yml`): no GitHub Actions workflow exists in this
  repository, and CodeQL was dropped on 2027-01-02. The GitHub Security tab is not a monitoring
  surface — security findings are watched in Grafana and Alertmanager. Renovate updates
  images/chart versions.
- Secrets are never committed. See §5.

Nodes: `nas` (worker; NFS exports + `local-path` on a dedicated SSD), `streaming` (control-plane; NVIDIA GPU; runs most apps),
`nuc0` (control-plane), `rbp2` (control-plane Pi), `rbp0`/`rbp1` (edge Pis: Pi-hole + WireGuard).

## 2. How a change reaches the cluster

Commit to `develop` → ArgoCD root app (`cluster/argocd/argocd-root.yaml`) syncs the
`cluster/argocd` directory recursively → each `projects/**/*.yaml` Application syncs its own source.

Consequences:

- `cluster/argocd/projects/` contains **Applications, not AppProjects**. The folder name is misleading.
- Editing `cluster/helm/**` only takes effect after the commit lands on `develop`.
- Never `kubectl edit/apply` a GitOps-managed resource; automated `selfHeal` reverts it.
- `cluster/infrastructure/**` is **not referenced by any Application** → applied by hand. That includes
  the Traefik middlewares and TLSStore, and the Traefik dashboard's `web` redirect. The router's
  release is not in that path: it is the Application `traefik`, auto-synced (`prune`, `selfHeal`), over
  the wrapper chart `cluster/helm/platform/traefik`, whose `values.yaml` is the live file (see
  [`docs/runbooks/traefik-release.md`](docs/runbooks/traefik-release.md)). K3s's Traefik addon is
  disabled in the node config.

## 3. App patterns

### A. Local chart (majority)

`cluster/argocd/projects/<area>/<app>.yaml`:

```yaml
spec:
  destination:
    server: "https://kubernetes.default.svc"
    namespace: media-stack
  syncPolicy:
    syncOptions:
      - CreateNamespace=true
  source:
    repoURL: "https://github.com/vyrtualsynthese/homelab.git"
    targetRevision: develop
    path: cluster/helm/media-stack/sonarr
```

The chart lives at `cluster/helm/<path>`; its version is `image.tag` in that chart's `values.yaml`.

### B. Remote chart + values (legacy for third-party apps)

```yaml
spec:
  sources:
    - repoURL: "https://github.com/rancher/local-path-provisioner.git"
      targetRevision: master
      path: deploy/chart/local-path-provisioner
      helm:
        valueFiles:
          - $values/cluster/helm/local-path/values.yaml
    - repoURL: "https://github.com/vyrtualsynthese/homelab.git"
      targetRevision: develop
      ref: values
```

The repo directory then holds only `values.yaml` (no `Chart.yaml`). Example: local-path.

Not the way to add an external chart: new work uses pattern D, and this one is converted separately.

### C. Vendored upstream chart

No chart in the repo is built this way any more: `postiz` was the last one, and it was retired on
2026-11-18. The pattern meant committing the full upstream chart and editing it in place, which has
no clean upgrade path. Do not start another one; use pattern D.

### D. Wrapper chart with the official chart as a dependency

The way external charts are consumed: the repo owns a small chart in `cluster/helm/` whose
`Chart.yaml` pins the upstream chart to an exact `version:`, and whose `values.yaml` pins the image
repository and tag of every container it renders. `charts/` and `Chart.lock` are gitignored for the
wrapper charts that need them (see `.gitignore`) — ArgoCD runs `helm dependency build` at sync
time. Examples:
`monitoring/prometheus`,
`monitoring/grafana`, `monitoring/loki`, `monitoring/fluent-bit`, `authentik`, `dashy`,
`filebrowser`, `platform/traefik`.

## 4. Conventions

- YAML: 2 spaces, lowercase keys.
- **CRLF**: every file in `cluster/argocd/**` uses CRLF. Strip `\r` when scripting
  (`... | tr -d '\r'`) and preserve CRLF when editing those files.
- Ingress is Traefik CRDs only (`traefik.io/v1alpha1`; the `traefik.containo.us` group that 2.x also
  served was deleted on 2026-11-21 with the v3 move), never `networking.k8s.io/v1`.
  - Internal, no TLS: `entryPoints: [web]`, host `app.kub.local`.
  - Internal TLS: `entryPoints: [websecure]` on the same `app.kub.local` host, with neither
    `secretName` nor `certResolver` (Traefik serves the default `kube-system/local-cert`, the
    `*.kub.local` leaf of the ashulab internal CA), `tls.options: internal-tls` from the
    `traefik-gate` chart, and a `web` router that only redirects. The Traefik dashboard
    (`traefik.kub.local`) is the reference case: `values.yaml` carries the route and
    `dashboard/redirect.yaml` its `web` twin. See `docs/runbooks/internal-ca.md`.
  - TLS on a resolvable name: `entryPoints: [websecure]`, host `app.kub.home.ashudev.com`, and
    `tls.options` with a per-app `TLSOption` copied from an existing chart. No `certResolver`: the
    name is a `*.kub.home.ashudev.com` one, so the `ashudev.com` wildcard already covers it and SNI
    serves it from the store.
  - Public: `ashuvidz.com`.
  - Cross-namespace middleware refs use `kube-system-<name>@kubernetescrd`.
- **SSO: native first.** When an application supports OIDC (or SAML, or any session-based SSO) itself,
  use that, not `authentik-forwardauth`. The middleware cannot carry an identity into the app — every
  browser that passes the gate is the same user — so it is the fallback for applications that only
  know a local login. The order is: native OIDC, then proxy auth where the app is built for it,
  then `authentik-forwardauth`, then `lan-only` alone with the reason written down.
  - A headers middleware is not authentication. Naming an app's route with one gates nothing; the
    middleware that authenticates is `kube-system-authentik-forwardauth`.
  - A route that keeps `lan-only` and no gate must say why in the chart, next to the middleware list,
    the way `qbittorrent` and `autobrr` do.
- **Every non-public route carries `kube-system-lan-only@kubernetescrd`.** The router forwards 80/443 to
  one cluster address, `192.168.1.46` (`streaming`), and Traefik routes on the `Host` header alone, so
  an ungated route answers the internet whether or not its hostname resolves publicly. The public list
  is `plex`, `seerr`, `ashuvidz.com` with `www.ashuvidz.com`, `ashudev.com` with `www.ashudev.com`,
  `dashy.ashudev.com`, `filebrowser.kub.home.ashudev.com` and `authentik.kub.home.ashudev.com` — the
  last one because it is the sign-in page of the page before it, and a gate whose login lives on the LAN cannot be used
  from outside. FileBrowser is public because the editor signs in from outside and its share links
  are opened by people with no account. Nothing else. `hack/check-exposure.sh` enforces it and must
  pass before a PR.
- Stateful apps: `strategy: Recreate`; one PVC per concern; `storageClassName: local-path` for config.
  Shared media/data volumes use one of the NFS classes, each a release of
  `cluster/helm/nfs/provisioner` with its own values file; the values directory is the list. There is no
  replicated volume class: Longhorn was abandoned after the 2026 disk failure and is not coming back.
- **Backups: `cluster/helm/backup/values.yaml` is the coverage matrix.** One OVH bucket in `GRA` and
  its nightly copy at Scaleway of the four cluster restic repositories (`nodes-nas`, `nodes-nuc0`,
  `nodes-streaming`, `nfs`), plus the two edge repositories (`edge-rbp0`, `edge-rbp1`) the Pi timers
  write. Adding or removing a stateful application means adding or removing its row in the same
  change, with the measured size beside it; a row that resolves to nothing fails that node's job on
  purpose. No job runs `restic init` — every repository is created once by hand, the mirrors from
  `docs/runbooks/backup-mirror.md`; the edge repositories are not copied. `backup-verify` runs nightly
  and is what proves a stream is still advancing; `BackupStreamStale` alerts when one stops, and
  `BackupCopyStale` when the copy does. The page
  is `docs/how-it-works/backups.md`, the procedure `docs/runbooks/restore.md`.
- LinuxServer images: `TZ=Europe/Paris`, `PUID=1100`, `PGID=1100`.
- Placement: `nodeSelector: kubernetes.io/hostname: <node>` — every workload is pinned to a named node,
  and its `local-path` volume lands on that same node. `streaming` for GPU and media work
  (`calibre-web-automated` and the rest), `nas` for storage-bound apps, `nuc0` for the general
  catalogue, `rbp2` for nothing but the control plane.
  Observability (Prometheus, Grafana, Loki) is a `nas` workload: ~50 GiB of `local-path` claims, no
  NFS. The NAS's `/mnt/ultrafaststorage` is reserved for the qbittorrent download export; nothing
  else goes there. `qbittorrent` is a `nas` workload for that reason: it writes the export on the
  disk that serves it and mounts the export root as a host path, while the *arrs read the same
  directory over NFS (`docs/runbooks/qbittorrent-to-nas.md`). A `local-path` claim cannot follow a
  move like that one — it binds to the node that first mounts it, so the claim and its volume are
  rebuilt on the new node, not moved. DaemonSets (`fluent-bit`, `prometheus-node-exporter`) are not
  pinned: they must
  run on every node, including `rbp2`. The old `node-type` label is retired; do not reintroduce it.
  Traefik is the exception in the other direction: one `Deployment` replica pinned to `streaming`,
  never a DaemonSet. The certificate store is one file with no lock, so a second router alongside the
  first re-requests every name and burns the weekly quota (task 482).
- Never pin a workload to `rbp2`. It is an ARM64 Raspberry Pi and several images have no ARM build.
- Resources: every container sets memory requests/limits; CPU requests are tiny (1m–100m).
- Monitoring: exporters expose 9707 (exportarr) with `prometheus.io/scrape` annotations; Prometheus
  scrapes via annotations.
- **Providers are European, EU member states only.** Every service holding the operator's data or the
  cluster's identity runs on a company headquartered in an EU member state with the data inside the
  EU: object storage, DNS, mail, registries, identity. Switzerland, the UK and Norway are out —
  European is not the test, EU is. OVHcloud and Scaleway comply; GitHub, the container registries and
  Let's Encrypt are open items. The record is
  [`2026-11-21-sovereign-eu-providers-only.md`](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-21-sovereign-eu-providers-only.md).
  What carries the homelab if it is lost, and where each copy is:
  [`docs/security/critical-points.md`](docs/security/critical-points.md).
- Every chart meets the contract in [`docs/charts/README.md`](docs/charts/README.md): `image.tag` is
  pinned `<tag>@sha256:<digest>`, `appVersion` is the version inside the tag with packaging dropped,
  and the numbered requirements are the authority for labels, probes and resources.
- Commit messages use an emoji prefix: `⬆️` upgrade, `🐛` fix, `🚀` feature, `♻️` refactor, `📝` docs.
  Other emoji prefixes appear in history and are fine; the prefix keeps the type scannable.

## 5. Secrets (never commit)

The inventory is [`docs/secrets.md`](docs/secrets.md). The chart that mounts or references a Secret
is the authority on its keys. A missing Secret shows as `CreateContainerConfigError`, not as a
failed sync.

## 6. Validate the rebased tree before the pull request (no cluster needed)

Rebase before you check: `git fetch origin && git rebase origin/develop`, then run everything below
on that tree. A rebase can bring in a page deletion that this branch still links to, and a check made
before it passes on a tree the pull request will not carry. That is how a `docs/README.md` row for
`decisions/README.md` outlived the move to the handbook by one handover. The procedure is
[`docs/running-it/ship-a-change.md`](docs/running-it/ship-a-change.md#branch-then-the-local-checks).

`hack/check-all.sh` is the gate in one command: it runs the steps below concurrently, streams each
step's output with a `[step]` prefix, and stops the other steps at the first failure, so a run costs
its slowest step rather than their sum (about a minute on a 28-core box) and a crash shows at once
(`CHECK_ALL_KEEP_GOING=1` runs every step).
`hack/check-all.sh --help` is the authoritative list of steps; a new checker is added to its `STEPS`
array in the same change that creates it, and this section names it. A checker that only works
against live hosts the gate cannot reach — currently `hack/check_pihole_parity.py`, which dials both
Pi-hole panels and needs `PIHOLE_RBP0_API_KEY` / `PIHOLE_RBP1_API_KEY` — is the one exception: it
is listed in `LIVE_ONLY` in `hack/tests/test_check_all_steps.py` instead of `STEPS`, and the test
fails with data if that list names a missing checker. The individual commands are kept
below because each is also run alone while working on its own subject.

Render every self-contained chart:

```bash
for c in $(find cluster/helm -name Chart.yaml | xargs -n1 dirname); do
  if grep -q '^dependencies:' "$c/Chart.yaml" && [ ! -d "$c/charts" ]; then
    echo "SKIP $c (needs helm dependency build)"; continue
  fi
  helm template test "$c" -f "$c/values.yaml" >/dev/null || echo "FAIL $c"
done
```

`hack/check-charts.sh` is that loop in bulk plus `helm lint`: requirement 11 of
[`docs/charts/README.md`](docs/charts/README.md) is both commands, and `helm template` masks a broken
document separator with the `# Source:` line it injects while lint does not. The script builds each
dependency chart in a temporary copy, so it lints every chart in the tree.

A chart needs `helm dependency build` when its `Chart.yaml` has a `dependencies:` block;
`hack/check-charts.sh` finds those charts itself, so there is no hand-kept list here.

`hack/check-app-version.sh` checks requirement 1 of [`docs/charts/README.md`](docs/charts/README.md):
every `appVersion` names the version inside the chart's `image.tag`, with the packaging suffix
dropped. It is the check to run after merging a Renovate image bump, which moves the tag alone.

`hack/check-config-keys.sh` renders each chart listed in `hack/config-key-checks.yaml` and fails
any key in its config file that the pinned dependency's `values.yaml` does not declare — the class
of failure that cost the FileBrowser cutover three syncs. A chart whose app rejects unknown config
keys at startup belongs in that manifest; the check names the key and its line in the rendered file.

`hack/check-pod-labels.sh` renders every chart and fails a pod template with no `metadata.labels`, or
one carrying a key beside `metadata` and `spec` — a labels block written one indent too shallow. Helm
and `kubectl --dry-run=client --validate=strict` both accept that object, the API server prunes the
stray keys, and the Application stays `OutOfSync` for good; that is what held `renovate` unsynced.
Requirement 9 of [`docs/charts/README.md`](docs/charts/README.md).

`hack/check-traefik-refs.sh` renders every chart, reads the hand-applied manifests under
`cluster/infrastructure/` (excluding the historical snapshot), and fails any `Middleware` or
`TLSOption` reference in `kube-system` — a `kube-system-<name>@kubernetescrd` name, a plain name with
`namespace: kube-system`, or a `traefik.ingress.kubernetes.io/router.middlewares` annotation — whose
object is not defined in the repository. Definitions come from the rendered charts, such as
`traefik-gate`, and from `cluster/infrastructure/traefik/`, where a namespace-less file counts as
`kube-system`.

`hack/check-chart-contract.sh` renders every chart and checks requirements 9 and 13 on the
repository chart's own templates: every object and pod template carries `app.kubernetes.io/name` and
`app.kubernetes.io/instance`, and a long-running container with a liveness probe has a readiness
probe on a different handler. A documented readiness exception is recorded in the chart README as
`<!-- chart-contract: readiness exempt — <reason> -->`; objects rendered by a pinned dependency chart
are left to that dependency.

`hack/check-docs.sh` runs the documentation checks: the generated pages still match their sources,
every relative link between pages resolves, every cited `docs/` path exists and every page is in the
nav, every page under `docs/` carries its banner, the application catalogue names exactly the
Applications that exist, no page holds a secret-shaped value, and no recipe calls a host the routes
page serves over TLS as `http://`. It ends with the staleness report, which prints and never fails.

`hack/check_host_addresses.py` reads `ansible/inventory/hosts.yml` as the one address authority and fails every copy of the NAS address that disagrees with it: the backup, FileBrowser and NFS provisioner chart values, the two network-policy egress rules, CrowdSec's whitelist and the edge firewall's cluster list.

`hack/check-private-keys.sh` fails when a tracked file carries a private key block, with the
exemptions the documentation secret scan already has (`docs/superpowers/`, `hack/fixtures/` and
`hack/tests/`). It is the whole-tree counterpart of that scan, which reads `docs/` only, and it is
what stops a combined certificate-and-key PEM from committing from a chart or a fixture.

`hack/check-api-removals.sh` scans the live cluster (when kubectl can reach it) and the manifests
under `cluster/` and `kubectl/` against the API removal table in `hack/check_api_removals.py`, so a
resource on an API that a K3s minor will remove is found before the upgrade. It needs no cluster for
the manifest half; `--self-test` runs its unit tests.

`hack/check_security.py` runs the security scanners as three steps: `trivy-config` gates CRITICAL
misconfigurations (reading `.trivyignore.yaml`, skipping `.ci/` and the historical Traefik
snapshot), `trivy-fs` scans dependencies and secrets, and `semgrep` runs the `p/default` ruleset at
ERROR (reading `.semgrepignore`). Trivy and Semgrep are installed by the Woodpecker `prepare` step
into `.ci/bin`; a missing tool fails the step with exit 2. Results stay in the CI log and commit
status, never a SARIF upload or the GitHub Security tab.

Check that ArgoCD references resolve (CRLF-safe):

```bash
while read -r p; do [ -d "$p" ] || echo "BROKEN PATH $p"; done < <(
  grep -rh '^    path:' cluster/argocd/projects | sed 's/^    path: *//' | tr -d "\"' \r")

while read -r v; do [ -f ".$v" ] || echo "BROKEN VALUES $v"; done < <(
  grep -rh '\$values/' cluster/argocd/projects | sed 's/.*\$values//' | tr -d "\"' \r" | sort -u)
```

Run the `hack/` checker suite (its dependencies are declared in `hack/tests/requirements.txt`):

```bash
uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests
```

`hack/tests/pytest.ini` runs it on every core through `pytest-xdist`, which is why that dependency is
declared. The docs-builder module is pinned to one worker with `xdist_group`: its class builds one
served tree in `setUpClass` and its tests add pages to it, so they cannot be split.

## 7. Open issues

Only open items belong here. Resolved work is recorded where it happened — the specs and plans
under `docs/superpowers/`, the cleanup records under `docs/cleanup/` and `docs/runbooks/` — not kept
as a second log in this file.

1. **Sync policy lives outside git, by design.** Auto-sync is enabled per Application from the ArgoCD
   UI — faster than a commit when debugging a pod. **No `Application` under
   `cluster/argocd/projects/` records `syncPolicy.automated`**, and a PR that adds it is a
   regression — for the reason the cluster shows, not the one it looks like: the root app does not
   reconcile the field, so the switch set in the interface survives every root-app sync and the
   Application stays `Synced` (measured 2026-12-10: `argocd-root` synced at 00:19Z, every Application
   `Synced`, most automated in the live objects, none in git). A file that writes it is a claim git
   cannot keep true. None of the project Applications carries it; the root application at
   `cluster/argocd/argocd-root.yaml` is the one that must (§8.4 of the design).
2. `cluster/infrastructure/**` is outside GitOps (§2).
3. **Backups run, a copy comes back, and a claim has been rebuilt from one.** One OVH bucket in
   `GRA`, four cluster restic repositories (`nodes-nas`, `nodes-nuc0`, `nodes-streaming`, `nfs`)
   copied nightly to a Scaleway bucket, and two edge repositories (`edge-rbp0`, `edge-rbp1`) written
   by the Pi timers. `docs/how-it-works/backups.md` is the page; the restore drills are in
   `docs/runbooks/restore.md` and `docs/runbooks/last-resort.md`. An etcd snapshot has been restored
   into a throwaway cluster as a single member; rejoining the other control-plane servers has not
   been rehearsed. The old k3s and NAS backup scripts remain broken and unused — see
   `docs/audit/ansible-hosts.md`.
4. `.github/renovate.json` is read from `main`, the default branch, so an edit merged to `develop`
   only takes effect after the next release lands on `main`. Its pull requests target `develop`.
   `ansible/` is covered (the edge Pis' compose stacks); `kubectl/**` and
   `cluster/infrastructure/**` are scanned by the Kubernetes manager but hold no image to update.
   `docs/runbooks/renovate.md` has the manager-by-manager coverage.
5. **K3s is on `v1.36.6+k3s1` on all four nodes**, moved with `system-upgrade-controller` against
   plans pinned to a version and a single hostname (`docs/runbooks/k3s-upgrade.md`). `1.37` is a
   decision of its own and has no card; widening a selector is what starts the next node. The
   controller's kubectl image is `v1.36.2` — a published `rancher/kubectl` tag, never the k3s patch
   name.

## 8. Rules

- Never commit secrets, kubeconfigs or `*.pub` keys (see `.gitignore`).
- Do not introduce a shared/library chart or restructure the per-app charts unless asked.
- Do not merge the app patterns into one. A and D are in active use, B is legacy and converted one app at a time, and C has no chart left in the repo: do not bring it back for a new app.
- Changes go through git. Never apply manifests by hand to "fix" drift.
- **Renovate pull requests are read before they are merged.** For each open one, check
  `gh pr view <n> --comments --json labels` and search project memory (all projects) for the package
  name and "breaking" before deciding. A comment starting `Held:` or a `stop-updating` label is a
  decision already made — never merge past it, whatever the checks say. When holding one, post a
  `Held: <reason and what unblocks it>` comment **and** add the `stop-updating` label (Renovate then
  stops rewriting the branch); list the hold in the handover. A known upstream incompatibility goes
  into `.github/renovate.json` as an `allowedVersions` rule on the package so the pull request is not
  reopened at all. The procedure is `docs/runbooks/renovate.md#merging-open-pull-requests`.
- Adding an app means adding the chart (or values-only dir) **and** the Application file; the root app
  finds it automatically via `directory.recurse`.
- Do not hardcode a count in prose that the tree already knows (Applications, charts, NFS classes,
  backup streams, check steps). Name the source instead, or update the number in the same change that
  moves it.
- No `CHANGELOG.md`. It was deleted on 2026-11-22, before the repository cut its first tag
  (`v1.0.0`, 2026-11-25), because it was a second copy of the commit log. A change is described in
  its commit message and its pull request; notes for a release, if one is ever cut, go in the GitHub
  release body and nowhere in the tree. Cutting one — two merge-commit pull requests, the tag and the
  body — is [`docs/runbooks/release.md`](docs/runbooks/release.md).

## 9. Cluster access

A `kubernetes` MCP server (containers/kubernetes-mcp-server) is configured globally in OpenCode and runs
as the **read-only** ServiceAccount `kube-system/opencode-mcp`, using `~/.kube/mcp-readonly.yaml`.

- RBAC lives in `kubectl/mcp-readonly-rbac.yaml` (applied by hand): built-in `view` plus read on
  nodes/PVs/namespaces/StorageClasses, IngressClasses, ClusterRoles and ClusterRoleBindings,
  `apiextensions.k8s.io` `CustomResourceDefinition`, the CRDs this repo uses, and the K3s addon
  objects (`helm.cattle.io` `HelmChart`/`HelmChartConfig`, `k3s.cattle.io` `Addon`) so addon drift is
  visible. `view` excludes Secrets by design.
- The upgrade plans are the one namespaced grant: a `Role` in `system-upgrade` reads
  `upgrade.cattle.io` `Plan`, which is where the pinned version and the target node of a K3s upgrade
  live. It is read-only: pointing a plan at a node stays the operator's step.
- The server config is `~/.config/opencode/kubernetes-mcp.toml` (`read_only = true`,
  `disabled_tools = ["configuration_view"]` so the token is never printed).
- The human kubeconfig stays cluster-admin (`system:admin`). Do not point the MCP server at it.
- **Shells are read-only too.** The `opencode` wrapper exports `KUBECONFIG=~/.kube/mcp-readonly.yaml`
  unless it is already set, so a tool shell, a child process and the `helm` it starts all authenticate
  as `opencode-mcp`; `kubectl exec`, `cp`, `port-forward` and every write answer `403`. An admin session
  is deliberate: `KUBECONFIG=$HOME/.kube/config opencode`. The decision is
  [`2026-11-23-agent-shells-read-only.md`](https://github.com/vyrtualsynthese/handbook/blob/main/docs/decisions/2026-11-23-agent-shells-read-only.md).
- To grant writes, create a scoped Role for the ServiceAccount and bind it — do not reuse admin.
- Observability has its own document: [`docs/observability-conventions.md`](docs/observability-conventions.md)
  covers the live stack, how to query Prometheus/Loki/Grafana without cluster access, the
  dashboards, the alert set and its known holes. Dashboards and alert rules live in Grafana's
  database, never in git — except the one snapshot under
  `cluster/helm/monitoring/grafana/export/traefik/`, which is a copy for review and restore and is
  applied by nothing.

### Configure through the API, not the operator's mouse

**Before asking a person to click something, look for a token.** App configuration, provider
cleanup, a blueprint re-apply and a sync trigger are all reachable over an HTTP API; handing them to
the operator wastes their turn and leaves no record of what changed.

| Target | Endpoint | Credential |
|---|---|---|
| Radarr, Sonarr, Lidarr, Prowlarr, Bazarr, Tautulli, Seerr, qBittorrent, autobrr, Kavita | each app's own REST API (`/api/v3/config/host` for the *arr settings, `/api/v1` on Prowlarr) | `<APP>_API_KEY` in `~/.config/secrets/homelab.env` |
| authentik | `https://authentik.kub.home.ashudev.com/api/v3/` — providers, applications, api tokens, blueprint apply | `AUTHENTIK_TOKEN` |
| n8n | `https://n8n.kub.home.ashudev.com/api/v1` — workflows, executions, credentials, tags; the key goes in the `X-N8N-API-KEY` header, not a bearer token | `N8N_API_KEY` |
| Traefik, Grafana, anything the MCP exposes | the Kubernetes API or the app's API, read-only | the MCP ServiceAccount |
| Vikunja | `https://vikunja.kub.local/api/v2` | `$VIKUNJA_MCP_TOKEN` (the bot `bot-opencode`), never `VIKUNJA_API_TOKEN`; the calls are in the `vikunja-board` skill |
| Argo CD | `https://argocd.kub.internal` — Applications, sync state, operation | `$ARGOCD_AGENT_TOKEN` (read the Applications only, never sync) exported as `ARGOCD_AUTH_TOKEN`; the recipe and the rotation are in [`docs/agent-access.md`](docs/agent-access.md#argo-cd-the-agents-token-and-the-operators-sign-in) |
| Livebox (router) | `http://192.168.1.1/ws`, the `sah` JSON API — port forwards, device list | `LIVEBOX_ADMIN_PASSWORD`; the login and the calls are in [`docs/agent-access.md`](docs/agent-access.md#the-router-and-the-login-it-takes) |

- **State the call in the report**, with the endpoint and the result code, so the next agent can
  repeat it instead of re-deriving it.
- **A secret value is the exception**: `view` RBAC excludes Secrets, so a value the agent has never
  seen has to come from the operator. Say which key and which Secret, and stop there.
- **A browser sign-in is the other exception.** An OIDC flow needs the human once; verify everything
  up to the redirect and ask for the click.
- **If no token exists, say which endpoint would have done it** and file that gap as a card. Argo CD
  was the worked example until 2026-12-10: no API token had been issued, so its calls went through the
  `argocd` CLI and the operator's 24-hour SSO session. Card #524 gave the agents a scoped account and
  a token that does not expire; the recipe is on the page linked below.

Long form, and the Argo CD sign-in: [`docs/agent-access.md`](docs/agent-access.md). The convention those
recipes serve — that a setting has an endpoint, the worked examples that prove it, and what stays
human — is [the handbook's page](https://docs.kub.internal/handbook/sessions/reaching-an-app/).
