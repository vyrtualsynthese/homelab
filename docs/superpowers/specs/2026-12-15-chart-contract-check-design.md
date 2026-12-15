# Chart label and readiness check — design

> **Goal.** Enforce requirements 9 and 13 of `docs/charts/README.md` on every chart the repository
> owns, rendered locally, without a cluster.

## Existing tools checked

`hack/check_pod_labels.py` already renders every chart through `hack/route_inventory.py` and checks
pod templates for non-empty labels and indentation. `hack/check_app_version.sh` is the model for a
chart-level check with an explicit exemption line in the chart. `hack/route_inventory.py` is the one
renderer and cache, so the new check uses it rather than running Helm itself. No Kubernetes policy
engine is needed for two rendered-object rules, and the repo has no such tool as a dependency.

## Scope

The new check is `hack/check-chart-contract.sh`, backed by `hack/check_chart_contract.py` and tested
by `hack/tests/test_check_chart_contract.py`. It renders every chart, splits the manifest by
`# Source:` and checks the documents whose source is `<chart-name>/templates/`: the templates this
repository owns. Objects rendered by a pinned dependency chart belong to that dependency and are not
rewritten by a wrapper. Helm `test` hook objects are skipped, as in `check_pod_labels.py`.

## Requirement 9 — standard labels

Every owned object, and every pod template under it, must carry non-empty
`app.kubernetes.io/name` and `app.kubernetes.io/instance` labels. The existing pod-labels check
keeps its indentation rule; this check adds the standard key requirement on top-level metadata and
pod templates. Local charts that predate the helper (`dashy`, `postgres`, `backup`, `alert-relay`,
`traefik`, `crowdsec`, `security-exporter`) are brought into line in the same change.

## Requirement 13 — meaningful readiness probe

On long-running workloads (`Deployment`, `StatefulSet`, `DaemonSet`, `ReplicaSet`,
`ReplicationController`, `Pod`), every container that has a `livenessProbe` must also have a
`readinessProbe`, and the two must not use the same handler (`httpGet` path/port, `tcpSocket`
port, `exec` command, `grpc` port). Batch workloads (`Job`, `CronJob`) take the documented batch
exception and are not checked.

Requirement 13 allows a shared endpoint when the app has no dependency that can fail while its
process stays up, and requires the reason in the chart README. The checker reads an explicit marker
from the chart README:

```html
<!-- chart-contract: readiness exempt — <reason> -->
```

The marker must carry a non-empty reason. Charts with an existing documented exception get the
marker without changing their probe behaviour; charts that lack a README get a short one. A chart
that introduces a new missing or duplicate readiness probe fails until it either fixes the probe or
records a reason.

## Wiring and documentation

`hack/check-all.sh` gets a `chart-contract` step. `AGENTS.md` §6 describes the check,
`docs/charts/README.md` names it in requirement 9/13 and the per-chart commands, and the check's
`--help`, `--only` and `--self-test` flags match the neighbouring checkers.
