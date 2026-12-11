# traefik

The cluster's ingress router, as a wrapper chart.

It depends on the official Traefik chart at one exact version and adds two things of its own: the
ConfigMap that carries the vendored CrowdSec plugin (`files/plugins/`, rendered by
`templates/plugin-configmap.yaml`), and the provider canary below
(`templates/provider-canary.yaml`). Everything else in the release comes from the upstream chart,
rendered with `values.yaml`. The wrapper exists so the version, the values, the plugin's source and
the image are in git and applied by ArgoCD, instead of a `helm upgrade` typed on a laptop.

## What is fixed, and why

- **The Application is named `traefik` and the destination is `kube-system`.** The chart builds its
  instance label as `<release>-<namespace>`, which is the live `traefik-kube-system`, and the
  Deployment's `spec.selector` is immutable. A different name renders a different selector and the
  sync fails instead of adopting the running objects.
- **`values.yaml` is nested under `traefik:`.** That key is what the wrapper hands to the subchart.
  Flattening it renders the chart's defaults: a second certificate resolver, the stock entry points
  and a claim nobody asked for.
- **ArgoCD syncs it on its own.** The live Application carries
  `automated: {enabled: true, prune: true, selfHeal: true}`: the operator switched it on in the Argo CD
  interface, and the file records none of it, because sync policy lives outside git (§7.1 of
  `AGENTS.md`). **The merge is the apply** — the change reaches the router on the next poll, `prune`
  included, and the one-replica `Recreate` deployment replaces the pod with nobody in the loop. To hold
  a change back, switch auto-sync off in the interface before merging.
  `docs/runbooks/traefik-release.md` has the consequence written out and the way to sync by hand.

## The provider canary

A Kubernetes provider that stops delivering leaves the router on its last good configuration, and
nothing says so: `/ping` answers, every existing route works, and the next route change simply never
appears. Traefik v3 publishes no failure counter, and an idle router legitimately reloads nothing, so
a freshness alert alone reports quiet clusters as dead watches.

The chart therefore carries a canary: a `Middleware` named `traefik-provider-canary` whose
`X-Provider-Canary` header a `CronJob` rewrites every ten minutes with that pod's own name. The CRD
provider builds every `Middleware` into the dynamic configuration, so each write is a configuration
change the router applies, and each application advances `traefik_config_last_reload_success`. The
rule `TraefikProviderNotDelivering` reads that age, guarded by the canary's own last successful run,
so neither an idle router nor a broken probe pages; the rule, its expression and the reasoning are
in [`docs/reference/alerts.md`](../../../../docs/reference/alerts.md).

The `ServiceAccount`, `Role` and `RoleBinding` are the canary's only grant: `get` and `patch` on that
one `middlewares.traefik.io` object, named by `resourceNames`. `patch` is object-wide — Kubernetes has
no field-level grant — so the boundary is one unreferenced `Middleware`, not one field of it. The pod
runs as 65532 with a read-only root filesystem, no capabilities and a `RuntimeDefault` seccomp
profile, writes its discovery cache to a `/tmp` `emptyDir`, and is pinned to `nuc0`. Its image is
pinned in `values.yaml` under `providerCanary:`, so Renovate can move it.

The Application excludes that one header from its diff. Without it, self-heal reverts the canary's
write within seconds — before Traefik's two-second debounce — and the router only ever sees the
configuration it already had. Measured on 2026-12-11: each run produced two writes and
`traefik_config_last_reload_success` did not move, so `TraefikProviderNotDelivering` fired on a
provider that was healthy. The rule writes `0` back on a legitimate sync, and the next run writes a
new pod name, so the field still changes once per run.

## CRDs are not synced

The Application sets `helm.skipCrds`, so ArgoCD never renders the chart's `crds/` directory. That
keeps the fifteen `hub.traefik.io` CRDs (which need a licence and gate nothing here) out of the
cluster, and leaves the ten `traefik.io` CRDs to the manual step that already exists.

A chart bump therefore needs its CRDs applied from a pulled tarball **before** anybody syncs:

```bash
helm pull traefik/traefik --version <new version> --untar --untardir /tmp/traefik-next
for f in /tmp/traefik-next/traefik/crds/traefik.io_*.yaml; do kubectl apply -f "$f"; done
```

`docs/runbooks/traefik-release.md` has the full procedure, including the render diff that has to be
read before the sync.

## Renovate

The dependency version and the image tag are managed by Renovate like every other chart in this
repository. A bump merged without the CRD step above still reaches the cluster, on the next poll after
the merge, with the previous CRDs in place — so run that step **before** the pull request merges. A
chart whose CRD is missing fails its first render, and the thing that stops rendering is the router.
