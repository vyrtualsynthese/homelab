# Watch a Traefik provider that stops delivering — design

**Status:** draft for approval · **Date:** 2026-12-11 · **Board:** homelab #943

## Intent

Make a stalled Traefik Kubernetes provider visible. `TraefikConfigReloadFailing` reads the
router's error log, so it sees a refused object and nothing when the watch simply stops feeding
one: the router keeps serving its last good configuration, `/ping` answers 200 and every existing
route works. The only thing that eventually shows it is a route change that never applies.

## What the live stack says

- Traefik v3.8.2 in `kube-system` exposes 18 `traefik_*` families. The config ones are
  `traefik_config_reloads_total` and `traefik_config_last_reload_success`; there is no failure
  counter (measured 2026-12-11 through the Prometheus datasource).
- `traefik_config_last_reload_success` advances on every applied configuration, so a refused
  object does not freeze it (the 2026-11-28 finding, kept in `docs/reference/alerts.md`).
- An idle router reloads nothing, which is why the 24 h branch was removed. Freshness alone cannot
  tell idleness from a dead watch; it needs a change that is guaranteed to happen.
- Traefik discards a provider message whose built configuration equals the previous one
  (`reflect.DeepEqual`, `pkg/server/configurationwatcher.go`, v3.8). A canary therefore has to
  change routing-configuration content — an annotation bump on an unchanging Service produces no
  reload at all.
- `kube_cronjob_status_last_successful_time` is scraped by kube-state-metrics, so the rule can
  require the canary itself to be healthy.

## Approaches

1. **Synthetic reload canary, plus a freshness age — chosen.** A CronJob touches a dummy object
   every 10 minutes; the alert fires when the router has applied no configuration for 30 minutes
   while the canary itself ran successfully. Catches a dead watch in about half an hour, does not
   fire on idleness, and does not page when the probe itself is broken.
2. **Change-correlated freshness, no writes.** Alert on reload age only while writes to watched
   resources happen. No probe object, but on this cluster writes are rare, so the rule fires only
   when a deployment is already in progress — not the case the card is about.
3. **Probe the canary route's effect with blackbox.** Strongest end-to-end signal, but a static
   probe configuration cannot assert a rotating value; it would need a prober of our own. Dropped.

Reuse check: Traefik publishes no failure counter and no provider health metric; the community
guidance is the same inference, reload age combined with evidence of change. Nothing to install —
the probe is a CronJob and a CRD object in the chart that already owns the router, and the rule
goes in the Grafana database beside the four existing Traefik rules.

## The design

**The canary object** — a `traefik.io/v1alpha1` `Middleware` named `traefik-provider-canary` in
`kube-system`, `spec.headers.customResponseHeaders.X-Provider-Canary: "0"`. The CRD provider
builds every Middleware into the dynamic configuration whether or not a router references it, and
a changed header value changes that configuration. A `Middleware` is chosen over a Service
annotation (deduped away) and over an `IngressRoute` route (a missing service would turn the
canary into a `TraefikConfigReloadFailing` page).

**The probe** — a CronJob `traefik-provider-canary` every 10 minutes, `concurrencyPolicy: Forbid`,
`backoffLimit: 0`, `activeDeadlineSeconds: 300`, `restartPolicy: Never`, image
`registry.k8s.io/kubectl:v1.37.4` pinned in `values.yaml` (the tag the authentik reload hook already
pins). That image is distroless — no `/bin/sh` — so the command is `kubectl` itself and the changing
value comes from the downward API, expanded by the kubelet into the args:

```yaml
command: [kubectl, -n, kube-system, patch, middleware.traefik.io/traefik-provider-canary,
          --type=merge, -p,
          '{"spec":{"headers":{"customResponseHeaders":{"X-Provider-Canary":"$(POD_NAME)"}}}}']
env:
  - name: POD_NAME
    valueFrom: {fieldRef: {fieldPath: metadata.name}}
```

with a ServiceAccount, a Role in `kube-system` granting `get` and `patch` on `middlewares`
(`traefik.io`) named `traefik-provider-canary` only, and a RoleBinding.

**The rule** — `TraefikProviderNotDelivering` in folder `homelab`, group `homelab-core`, `for: 10m`,
`noDataState: OK`, labels `severity: warning` and `board: card` (the router keeps answering; this
is a work item, not a page):

```promql
(time() - traefik_config_last_reload_success > 1800)
  and on()
(time() - kube_cronjob_status_last_successful_time{namespace="kube-system", cronjob="traefik-provider-canary"} < 1800)
```

The `and on()` guard is the second condition on purpose: if the canary stops succeeding, the probe
is no longer evidence of anything and the rule stays quiet. `JobFailed` covers a canary job that
runs and fails.

## Non-goals

- No new exporter, no changes to Prometheus scrape config: both metrics already arrive.
- No alert on the canary's own absence (a deleted CronJob or a suspended one is silent; recorded as
  a limit below).
- No touch of `TraefikConfigReloadFailing`, which keeps the refused-object case.

## Limits, written down

- A canary job that never starts (suspended, deleted, mis-scheduled) leaves the freshness rule
  silent and the watch unwatched. The CronJob lives in the router's own chart, so it is
  GitOps-managed and its deletion is a diff, and `JobFailed` covers a run that fails.
- The rule proves the provider delivered *something*, not which object: the canary's own write is
  the signal. A watch that delivers some objects and not others is not detectable this way.

## Verification

- Render the chart (`hack/check-charts.sh`) and lint the CronJob, Role and Middleware.
- `POST /api/v1/eval` the rule's expression as stored.
- After the sync: the CronJob's next run advances `traefik_config_last_reload_success`, and the
  canary Middleware's header equals that run's pod name. Then suspend nothing and confirm the rule is
  `Normal` — evaluated, not NoData — on `/alerting/list`.
- Security pass: the Role is the only new write grant, limited to one named CRD object.

## Pages this change touches

- `docs/reference/alerts.md`: the rule's row in the table, a paragraph beside the four Traefik
  rules, and the removal of the matching *Known gaps* entry.
- `cluster/helm/platform/traefik/README.md`: the canary, since that page lists what the wrapper
  adds beside the upstream chart.
