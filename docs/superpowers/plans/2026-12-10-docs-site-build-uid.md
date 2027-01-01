# Plan: the docs-site build keeps no root

> **In one line.** The chart gives the builder one unprivileged uid, one root `chown` and nothing
> else, so the card's "runs as its own uid" holds for the process that parses untrusted files.
>
> **Use it when** you are implementing `2026-12-10-docs-site-build-uid-design.md` · **Kind:** record

Design: [`2026-12-10-docs-site-build-uid-design.md`](../specs/2026-12-10-docs-site-build-uid-design.md).

## Task 1 — one uid in the values, and a revision bump

- Modify `cluster/helm/docs-site/values.yaml`: add `builder.uid: 65534` and `builder.gid: 65534`
  with a comment saying the pod runs as it and the claim is handed to it once; move
  `builder.revision` from `"6"` to `"7"`.
- Verification: `helm template docs-site cluster/helm/docs-site -n docs` renders.

## Task 2 — the CronJob runs as that uid, and hands the claim over once

- Modify `cluster/helm/docs-site/templates/cronjob.yaml`:
  - pod-level `securityContext`: `runAsUser`/`runAsGroup` from the values, `runAsNonRoot: true`,
    `seccompProfile.type: RuntimeDefault`;
  - the builder container: `allowPrivilegeEscalation: false`, `capabilities.drop: [ALL]`, and no
    `add` block (the SETUID/SETGID/DAC_OVERRIDE comment goes with them);
  - `initContainers`: `claim-ownership`, the server image, root with `CHOWN` only,
    `chown -R <uid>:<gid> /data` guarded by `stat -c %u /data`.
- Verification: render, and read the builder's `securityContext` back from the rendered YAML.

## Task 3 — the Deployment hands the claim over too

- Modify `cluster/helm/docs-site/templates/deployment.yaml`: the same `claim-ownership` init before
  `prepare-site`; `prepare-site` now runs as the build uid, so the placeholder it writes belongs to
  the same user the builder writes with. Rewrite the comment that says it runs as root.
- Verification: render, and confirm `prepare-site` is not root.

## Task 4 — the script writes its cache wherever it runs

- Modify `cluster/helm/docs-site/files/build.py` in `_run_zensical`: set `HOME` and `XDG_CACHE_HOME`
  into the checkout on every run, not only when the child is dropped; keep the `chmod` under the
  drop. Update `build_identity()`'s docstring to say the deployed builder is never root.
- Verification: `python3 cluster/helm/docs-site/files/build.py --dry-run` on this repository; the
  test file for the builder passes.

## Task 5 — a test that fails if root comes back

- Create `hack/tests/test_docs_site_builder_uid.py`: render the chart, assert every container's
  effective uid (pod default, container override) is non-zero except `claim-ownership`, that the
  builder adds no capability, that it drops all, and that `automountServiceAccountToken` stays false.
- Verification: `uv run --with-requirements hack/tests/requirements.txt python -m pytest -q
  hack/tests/test_docs_site_builder_uid.py`.

## Task 6 — the pages that say what the uid does

- Modify `cluster/helm/docs-site/README.md`, section "The build processes repository files, not
  repository code": the pod runs as 65534 with no capability, the claim is handed over once by an
  init container, and the token is readable by the build because the build is the same uid — the
  reason it is acceptable (read-only PAT over content the builder already downloads, no repository
  code runs).
- Modify `docs/runbooks/docs-site-first-run.md`: the "What bounds the risk" bullets, and one line in
  the 2026-12-02 paragraph at the top.
- Verification: `hack/check-docs.sh` passes with the pages staged.

## Task 7 — verify the branch, then hand the card over

- Run `hack/check-charts.sh`, the full `hack/tests` suite, `hack/check-exposure.sh` and
  `hack/check-docs.sh --base origin/develop`.
- Commit, rebase on `origin/develop`, push, open the pull request, and post the handover comment on
  card 845.
