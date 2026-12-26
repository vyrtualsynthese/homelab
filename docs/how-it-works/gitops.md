# How a change reaches the cluster

> **In one line.** A normal application change is a commit and a merge: ArgoCD applies what
> `develop` says. Three documented exceptions — hand-applied infrastructure, secrets and the
> auto-sync switch — leave that path.
>
> **Use it when** you are changing an application, adding one, or wondering why a sync did not happen
> · **Verified** 2026-12-15, paths re-checked 2026-11-23, branch gates and release method 2026-11-26 · **Kind:** explanation · **Sources**
> `cluster/argocd/`, `cluster/helm/`, `cluster/infrastructure/`, `docs/charts/README.md`.

## A commit's journey

A merge into `develop` is how a normal change reaches the cluster. ArgoCD compares each application
with git and applies the difference; a commit on a branch changes nothing.

Both permanent branches are protected on GitHub. Since 2026-11-26 a change reaches `develop` only
through a pull request: a direct push, a force push and a deletion are refused even for an
administrator. `main` already refused a force push and a deletion. The post-release sync is therefore
a pull request from `main` into `develop`, merged with a merge commit; a rebase merge would replay the
release commits a second time. The release itself is `develop` into `main`, merged with a merge commit
as well: GitHub's rebase merge refuses a branch that has merge commits in it, and `develop` now holds
the sync ones, so the release uses the same method — settled on 2026-11-26 when `v1.1.0` went out. One
merge commit per release on `main` is the accepted cost. [Cutting a release](../runbooks/release.md) is
the procedure.

```mermaid
flowchart LR
  commit[commit on develop] --> root[argocd-root]
  root -->|every Application file| apps[cluster/argocd/projects]
  apps -->|names one chart| helm[cluster/helm or a values file]
  helm -->|rendered| cluster[(the cluster)]
```

The root Application
([`cluster/argocd/argocd-root.yaml`](../../cluster/argocd/argocd-root.yaml)) watches
`cluster/argocd` with `directory.recurse: true`, so it finds every Application file under
`projects/` without being told. It is the only Application that records automation, with `prune`
and `selfHeal` on. Each Application it finds pins `targetRevision:
develop` and points at one chart, or at a values file for a remote chart.

## The repository in one screen

| Path | What lives there |
|---|---|
| `cluster/argocd/` | The root Application and `projects/` — one YAML file per application. The folder holds Applications, not ArgoCD "projects", despite its name. |
| `cluster/helm/` | One chart per application, plus directories holding only a `values.yaml` for remote charts. |
| `cluster/infrastructure/` | Traefik configuration, middlewares, the TLS store and storage classes. **No Application owns this path**: it is applied by hand. The router's own release is not here — it is the Application `traefik` over `cluster/helm/platform/traefik`. |
| `kubectl/` | One-off manifests and the read-only RBAC for cluster access. |
| `ansible/` | Host preparation playbooks, outside GitOps. |
| `hack/` | The checkers — links, public exposure — the board tooling and one-off scripts such as `internal-cert.sh`. |

## Four ways a chart is consumed

- **A — local chart.** A chart under `cluster/helm/` that the Application names. Most applications.
  Example: `cluster/helm/media-stack/sonarr`.
- **B — remote chart plus a values file.** Two sources: the upstream chart repository, and this
  repository as a values ref. Legacy; one file still uses it — `local-path`.
- **C — vendored upstream chart.** Committing the whole upstream chart and editing it in place. The
  last chart built this way, `postiz`, was retired on 2026-11-18 and nothing uses the pattern now;
  new external charts are D.
- **D — wrapper chart.** A small chart here pins the official chart as a dependency at an exact
  version and pins every image it renders. The way new external charts are consumed: `monitoring/`,
  `authentik`, `dashy`, `filebrowser`, and `nfs/provisioner`, whose one chart serves all seven NFS
  exports with a values file each.

An Application that points at a path with no chart renders nothing and still reports `Synced`, which
is how the NFS provisioners sat broken until 2026-11-19. `docs/cleanup/` and `docs/superpowers/` keep
the resolved records.

## Why auto-sync is not in git

Auto-sync is a switch per Application in the ArgoCD interface, and no Application file records it —
the root Application is the exception, because its job is to keep `cluster/argocd` itself in step.

A pull request that adds `syncPolicy.automated` is therefore a regression, though not for the reason
it reads like: a root-app sync does not rewrite the field, because Argo CD does not report it as a
difference. On 2026-12-10 the root app's last sync left every Application `Synced`, most of them
automated in the live object while git records the field for none. A file that writes it is a claim
git cannot keep true, and a reader who trusts it is wrong about which switch is on. Leave it out and
set the switch in the interface.

What to do when a sync stops:

1. Read the Application's status in the ArgoCD interface. `OutOfSync` with no sync means automation
   is off; re-enable it there.
2. `Sync failed` with a diff means the commit is wrong — fix it in git, do not patch the cluster.
3. `Unknown` or `Missing` usually means the chart or values path is wrong.

Never `kubectl edit` or `apply` a resource ArgoCD manages: `selfHeal` reverts it at the next
comparison. An Application's own `syncPolicy` is the exception, for the reason above — the root app
does not track it — which is why [restore.md](../runbooks/restore.md) pauses an Application's
automation with a `kubectl patch` and it holds.

## What to edit for a change

| I want to change | Edit | Then |
|---|---|---|
| an image tag | `image.tag` in that application's `values.yaml` | merge, sync, check the pod restarts |
| a setting, environment variable or resource | the same `values.yaml` | merge, sync |
| a hostname, route or access gate | the chart's IngressRoute and its middleware list | merge, sync, open the URL |
| a secret | nothing in git — create or update the Secret in the cluster | restart the pod; see [secrets.md](../secrets.md) |
| add an application | a chart under `cluster/helm/` and an Application file under `cluster/argocd/projects/` | the catalogue is [applications.md](applications.md) |
| a cluster-wide Traefik rule or storage class | `cluster/infrastructure/` | applied by hand, outside GitOps. The router itself is not here: its release is `cluster/helm/platform/traefik`, applied by the `traefik` Application, which syncs itself |

## Validate before merging

Run the checks for what you changed, from its chart directory:

```bash
helm lint . --namespace <ns>
helm template <release> . --namespace <ns> | kubeconform -strict -summary
```

Then `hack/check-exposure.sh`, which fails if a non-public route lost the LAN gate. The full chart checklist is in
[`charts/README.md`](../charts/README.md#checking-a-chart-against-this-list).

The branch, pull request and merge steps are in the workstation contract
(`~/.config/opencode/AGENTS.md`) §Git workflow; the board steps are in its §Task board, with the long
form on [The board and worktrees](https://docs.kub.internal/handbook/sessions/board-and-worktrees/).
