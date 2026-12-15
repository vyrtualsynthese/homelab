# Ship a change

> **In one line.** Find where the value lives, branch from `develop`, rebase, run the checks on the
> rebased tree, open the pull request — then watch the Application pick the commit up and prove it
> with a status and a pod age.
>
> **Use it when** you are changing a chart, a value, a route or a secret and want it on the cluster ·
> **Verified** 2026-12-15 · **Kind:** how-to
>
> **Sources** `AGENTS.md` §2 and §6, `hack/check-all.sh`, `hack/check-charts.sh`, `cluster/argocd/projects/`

The commit's journey is [gitops.md](../how-it-works/gitops.md); this page is the doing.

```mermaid
flowchart LR
    E[Edit the chart or values] --> B[Branch, rebase onto develop]
    B --> C[Local checks on the rebased tree]
    C --> P[Commit, push, pull request]
    P --> M[Merge to develop]
    M --> S[ArgoCD sync]
    S --> V[Verify]
    S -- stops --> T[The syncPolicy.automated trap]
```

## Before you edit

Find the value first: editing the object in the cluster cannot work, because `selfHeal` reverts it to
git.

| I want to change | Edit |
|---|---|
| an image, a setting or a memory limit | that application's `values.yaml` |
| a hostname, a route or an access gate | the chart's IngressRoute and its middleware list — every non-public route keeps `kube-system-lan-only@kubernetescrd` |
| a secret | nothing in git: create or update the Secret, then restart its pod — but never an app on a borrowed volume, where a restart loses the volume ([storage.md](../how-it-works/storage.md)); [secrets.md](../secrets.md) |

Four patterns decide where the version lives:

- **A, our own chart** — `image.tag` in its `values.yaml`; the template is ours to fix.
- **B, upstream chart plus our values** — only `values.yaml`, the chart version in the Application.
  Legacy: convert on next touch.
- **C, vendored chart** — upstream's files; change `values.yaml` unless you mean to fork.
- **D, wrapper chart** — pins the upstream `version:` in `Chart.yaml` and the image in `values.yaml`;
  both are yours to bump.

## Branch, then the local checks

`develop` is integration, `main` is production. Neither takes a direct commit: branch from `develop`
and let the pull request be the record.

Rebase before you check, because a rebase can delete a page this branch still links to:

```bash
git fetch origin && git rebase origin/develop
```

When `docs/decisions/` moved to the handbook, a branch that still cited `decisions/README.md` passed
both `check-docs.sh` and `mkdocs build --strict`; the rebase then landed the deletion, and nothing
ran again before the handover. Both runs had passed on a tree the pull request never carried. Run the
checks below on the rebased tree, not before it.

From the chart directory:

```bash
helm lint . --namespace <ns>
helm template <release> . --namespace <ns> | kubeconform -strict -summary
```

`lint` catches a malformed chart, `template` renders it, and `kubeconform -strict` rejects what the
API would. `kubeconform` is not installed here: if it is missing, record the check as not run and
treat `lint` and `template` as the gate, or fetch it from
`github.com/yannh/kubeconform/releases`. A chart with `dependencies:` and no `charts/` needs
`helm dependency build` first.

Then, from the repo root, run the gate. It is one command, and the steps run side by side:

```bash
hack/check-all.sh               # every step below, concurrently
```

```bash
hack/check-charts.sh            # helm lint and helm template on every chart
hack/check-pod-labels.sh        # every pod template carries its labels under metadata
hack/check-docs.sh              # generated pages, links, nav, banners, secrets
hack/check-exposure.sh          # a non-public route must keep its LAN gate
hack/check-app-version.sh       # every appVersion names the version in image.tag
hack/check-config-keys.sh       # a config key must exist in the pinned chart's schema
hack/check-private-keys.sh      # no tracked file carries a private key block
hack/check-api-removals.sh      # no removed Kubernetes API is referenced
uv run --with-requirements hack/tests/requirements.txt python -m pytest -q hack/tests
```

`check-all.sh` prints one line per step and quotes the log of any that failed; a run costs its
slowest step, about a minute on this box against seven serially. The individual commands are here
because each is also run alone while working on its own subject, and `--only <step>` limits
`check-all.sh` to one of them.

Two things make the steps cheap. The chart renderers share one cache
(`~/.cache/homelab/chart-render`, keyed by a digest of the chart and the Helm version, disabled with
`HOMELAB_RENDER_CACHE=off`), so a dependency build and a render are done once per change rather than
once per check. The checker suite runs on every core (`hack/tests/pytest.ini`, through
`pytest-xdist`); its dependencies are declared beside it in `hack/tests/requirements.txt`.

The exposure check is the gate. The last command runs the checker suite against the fixtures under
`hack/tests/`.

The chart contract is [charts/README.md](../charts/README.md#checking-a-chart-against-this-list).

## Commit and pull request

With the checks green on the rebased tree, commit and push:

- One logical change per commit, squashed before review, with an emoji prefix: `🚀` feature, `🐛` fix,
  `⬆️` upgrade, `♻️` refactor, `📝` docs.
- `git push origin <branch>`. Rebase, never merge.
- Open the pull request against `develop`.

A release of `main` is a different pair of merges — `develop` into `main` and then `main` back into
`develop` — and [Cutting a release](../runbooks/release.md) is that procedure.

The long form — worktrees, handover, review — is [`AGENTS.md`](../../AGENTS.md) §6, "Validate the
rebased tree before the pull request".

## Merge and sync

The merge is the new desired state: the root Application watches `cluster/argocd` with
`directory.recurse: true`, so no one has to name a new Application.

The sync itself does not follow: auto-sync is a switch per Application, held in the cluster, never in
git. **No Application file records `syncPolicy.automated`**; the root app is the exception.

- With the switch on, it applies the merge on its own within a few minutes.
- With it off, it stays `OutOfSync` until someone presses **Sync**, or switches automation on, in the
  interface.
- `cluster/infrastructure/` is outside GitOps: a merge changes nothing; it is applied by hand.

## Verify

Read the Application, then its pods:

```bash
kubectl -n argocd get application <name> -o custom-columns=\
'SYNC:.status.sync.status,HEALTH:.status.health.status,REV:.status.sync.revision'

kubectl -n <ns> get pods -o wide
kubectl -n <ns> logs deploy/<name> --tail=50
```

`Synced` and `Healthy` with `REV` at the merge commit is the proof. A pod older than that commit
means no rollout — but only when the change altered the pod template; a route, hostname or gate
change rolls nothing, so open the URL and read the IngressRoute.
[Homelab · Applications](https://grafana.kub.internal/d/homelab-applications) shows the app's row over
time — replicas ready, restarts, memory — and
[Homelab · Health](https://grafana.kub.internal/d/homelab-health) whether anything fired.

## If the sync stops

- `OutOfSync` with no error and no new revision: the switch is off. Re-enable it in the interface.
- `Sync failed` with a diff: the commit is wrong. Fix it in git; a `kubectl patch` is reverted.
- `Unknown` or `Missing`: the chart path or the values file the Application names does not exist.
  [applications.md](../how-it-works/applications.md) is the catalogue of what each one points at.

The switch you set in the interface is the one that keeps working, and `syncPolicy.automated` in an
Application file is the trap. The root app does not reconcile the field, so git and the cluster can
say different things and every Application still reports `Synced`: on 2026-12-10 the root app synced
at 00:19Z with all 69 of them `Synced`, 67 automated in the live object, while
`cluster/argocd/projects/**` records the field for none. A file that writes it is a claim git cannot
keep true.

Leave the field out. Set the switch in the interface, and turn automation off there rather than in a
commit.
