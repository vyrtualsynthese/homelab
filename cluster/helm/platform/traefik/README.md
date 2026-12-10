# traefik

The cluster's ingress router, as a wrapper chart.

It depends on the official Traefik chart at one exact version and adds one object of its own: the
ConfigMap that carries the vendored CrowdSec plugin (`files/plugins/`, rendered by
`templates/plugin-configmap.yaml`). Everything else in the release comes from the upstream chart,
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
