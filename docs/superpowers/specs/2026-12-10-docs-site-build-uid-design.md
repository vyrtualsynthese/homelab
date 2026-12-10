# The docs-site build keeps no root

> **In one line.** The builder pod runs as one dedicated unprivileged uid with every capability
> dropped, so nothing that parses an untrusted repository's files is root.
>
> **Use it when** you change the docs-site chart's security context, its claim, or the builder's
> process model · **Kind:** record · **Card:** #845

## Intent

The card asks that the build run as its own uid rather than as the owner of every published site
directory. Today the CronJob declares no `runAsUser` and the pinned image declares no `User`, so the
pod starts as **root**; `build_identity()` in `cluster/helm/docs-site/files/build.py` drops only the
`zensical` child to uid 65534, and the root parent fetches the tarballs, parses every repository's
`mkdocs.yml` as YAML, publishes the sites, and owns the whole `/data` volume.

Half the card had already gone stale: it says "a repository hook runs as the uid that also owns every
published site directory", but `hooks:` are refused outright since the Zensical move on 2026-12-02 —
no repository code runs in the build at all. What is left is the real finding: a process chewing on
untrusted input holds root with `DAC_OVERRIDE` over the volume, and every published tree belongs to
root.

## Approaches

| | what it does | trade |
|---|---|---|
| **A — one unprivileged uid** (chosen) | The pod runs as 65534 with `runAsNonRoot` and every capability dropped; a one-shot root init container hands the claim over with nothing but `CHOWN`. | The uid split goes: anything the build runs can read the token from `/proc/1/environ` and write any published site, because it is the same uid that owns the tree. Accepted — the token is a read-only fine-grained PAT over exactly the repositories the builder already downloads, and no repository code runs. |
| B — keep root and the split | Nothing changes; the child is already 65534, so the card reads as answered. | Root stays in the path that parses every repository's `mkdocs.yml`. |
| C — two pods | A fetcher that holds the token, a renderer that never does. | Real separation, and a second workload, an ordering problem and a state hand-off for a one-minute cron builder. |

A wins because it removes the only root in the path without inventing a second workload, and because
the asset the split protects (the token) grants read access to content the pod already fetches.

## Decisions

- **uid 65534, gid 65534** — the uid `build_identity()` already drops to, so the runbook's sentence
  about "uid 65534" stays true and the hand-over is a `chown` to the uid the child already had.
- **Root survives in one place only**: an init container that `chown -R`s `/data` when its top level
  is not already the build uid, with `CHOWN` as its only capability. `local-path` is a hostPath, and
  kubelet applies no `fsGroup` to a hostPath volume (`docs/charts/README.md`, "Changing the UID breaks
  the config volume"), so this is the standard hand-over; the provisioner now creates a new volume
  `0777` owned by 1100, but this claim predates that and is root-owned.
- **`build_identity()` stays.** The deployed builder is never root, so it returns `None` and the drop
  is inert; it still protects the one case where a human runs `build.py` as root.
- **`HOME` and `XDG_CACHE_HOME` point into the checkout unconditionally.** They were set only on the
  drop path; the image's `HOME` is `/root`, which uid 65534 cannot write.
- **`seccompProfile: RuntimeDefault`** on the builder and its init containers, which is requirement 15
  of `docs/charts/README.md` and was missing from this chart.
- **`builder.revision` moves to `7`**: the run's environment changed, so the pairs the previous pod
  failed are retried once (the chart's own rule).

## Non-goals

- nginx: already uid 101, non-root, read-only root filesystem.
- Stopping the builder from reading the token. It needs the token, and it is the same uid.
- Two-pod separation (approach C).

## Verification

- `helm template` shows the CronJob's builder as `runAsUser: 65534`, `runAsNonRoot: true`,
  `capabilities.drop: [ALL]` and no `add`, with `automountServiceAccountToken: false` unchanged.
- A test renders the chart and fails if any container other than the claim hand-over runs as root.
- On a scratch tree, running `build.py` as uid 65534 produces files it owns and needs no capability.
- A real run over the live claim keeps publishing: the init `chown`s once, the next run's guard is a
  no-op, and `kubectl -n docs logs` prints the usual summary line.
