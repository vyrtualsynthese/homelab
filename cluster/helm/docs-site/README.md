# docs-site

Every repository under `vyrtualsynthese` that carries a `docs/` folder, rendered as a Zensical
site and served on the intranet at `https://docs.kub.internal`, where `/` opens on the handbook and
`/sites/` is the catalogue of every build.

This chart is self-contained (pattern A): there is no upstream chart for it. The builder is a Python
script shipped in the chart (`files/build.py`), rendered into a ConfigMap, and run by a CronJob every
minute. A second workload is an unprivileged nginx that serves the resulting directory read-only.

## What is built

- Only `main` and `develop`. Feature branches, tags and worktrees are out of scope.
- One site per (repository, ref), served at `/<repo>/<ref>/` — or at `/<repo>/` when the repository
  publishes one branch only, so that path names no branch.
- `/` is a redirect, not a page: the handbook holds what is true whichever repository you are
  reading, so every request for the root is sent to it. nginx answers with a `302` to the chart value
  `frontPage` — the handbook's served path, `handbook` — and checks the served tree on every request,
  so a failed build (whose previous site still answers) keeps the front door, while a handbook with no
  site at all sends the reader to `/sites/` instead of a 404.
- `/sites/` is the catalogue, and the only place a failed build says why: one card per repository,
  one row per branch that exists, the time of its last build and, when there is no site, the reason.
  A branch that has gone keeps neither: its path stops answering and its row leaves the catalogue. It
  is deliberately unlinked from the front door — a reader arrives there because a failed build sent
  them the address, or by knowing it — and nginx never writes it; the builder does, one directory
  down, because a root `index.html` would be served in place of the redirect.
- A failed build never replaces a working site: the previous one keeps serving and the catalogue
  says what broke and when. A branch that disappears, and a branch that drops its `docs/` folder,
  lose the tree they published instead — the first leaves the catalogue, the second keeps its row
  explaining the hole. Only a failed build on a branch that still exists keeps the previous site. A
  repository whose branch count changes moves its whole tree, and the path it left behind is removed
  — so a URL that names a branch stops answering once that branch is no longer one of several. A
  state written before the shape was recorded per pair is answered from
  the served tree instead: an index at the repository root belongs to the one-branch shape, so a
  repository that just gained a second branch has that index removed with the rest of the old tree.
- A repository joins by carrying a `docs/` folder with at least one Markdown file. Nothing is added
  to this repo, the chart or a list — discovery is the GitHub API. A repository leaves by dropping
  the folder, or by being deleted on GitHub: the run that finds GitHub answering `404` for it removes
  `/<repo>/` whole and its rows with the catalogue entry. GitHub answers `404` for a repository a
  selected token cannot see too, so that case also loses its tree and is rebuilt if it returns. A
  repository the token can no longer read but which answers `403` is not that — it keeps its tree,
  frozen, and its row says why. One `404` is accepted as a deletion on purpose; the run prints a
  `# forgot` line per removal, and a run that forgets more than one prints a `# removal burst:` line
  the `DocsSiteRemovalBurst` rule alerts on (card #711).
- A repository that ships its own `mkdocs.yml` is built from it. Otherwise the shared template in
  `files/mkdocs.yml.tpl` is used: the shared theme, search, Mermaid, navigation from the file tree, so
  adding a page needs no nav edit. A site whose documentation has no `index.md` gets a generated
  landing page listing its pages.
- The theme is stated once, in `files/mkdocs.yml.tpl`. A repository whose own config declares no
  `theme:` gets that block appended at build time, so a repository states its look in one place or
  not at all. `theme.name: material` maps to Zensical's built-in theme; the identity (mark, favicon,
  palette, no Google Fonts request) is in that block.

## The identity and the branch bar

The site wears the AshuLab mark: navy `#0B1220`, cyan `#2DD4FF`, paper `#E8EEF5`, taken from
`assets/branding/ashulab/` at the root of this repository. `files/ashulab.css` carries the theme
(header, links, code, tables) and the branch bar's styling; `files/ashulab-badge.svg` and
`files/ashulab-badge-transparent.svg` are copies of the master mark, because a Helm chart can only
read files inside its own directory. Refresh those two copies when the mark changes — the build
script cannot reach `assets/`.

The builder publishes all three at `/brand/` before it builds anything, so they answer even on a run
that builds nothing, and every page links them at that absolute path. The shared template declares
them; for a repository built from its own config, the builder adds the stylesheet link and the bar to
the rendered HTML instead. That is also why the bar carries its own class names and no dependency on
the repository's configuration.

Under the header, every page carries one bar: the way back to `/`, the repository, and the branch
chips. Only the branches actually published for that repository appear — usually `main` and
`develop`, one of them when the other has no `docs/` — and a repository that publishes one branch
carries no chips at all, since there is nothing to switch between. A chip opens the same page on the
other branch, and that branch's start page when the page does not exist there, so the reader never
lands on a 404.

Stamping happens after the builds, over the served tree rather than the checkout: what a chip may
offer depends on the pages that actually exist. A page already carrying the current stamp is left
alone; a repository rebuilt in the run has both of its branches restamped, because the page list on
one side may have changed what the other side can offer. Delete a page by hand and the next run
leaves a stale chip until that branch is rebuilt — a cosmetic loss, not a broken link, because the
fallback is the branch root.

The bar is attached after `</header>`, which is the theme's markup, not a documented extension point;
Zensical keeps the `md-` class names and the header the stylesheet targets. A theme that renames the
header still gets the bar after `<body>`; one that removes both gets a line in the pod log and leaves
the page as the builder wrote it.

`--strict` (or `-s`) is never passed on the command line. Repositories link to files outside `docs/`,
and a strict build would fail on them forever; a repository that wants warnings to fail sets
`strict: true` in its own `mkdocs.yml`.

Zensical resolves `docs_dir` and `site_dir` against the config file and requires both to sit inside
that project root, so the builder writes the config it builds from into the checkout
(`.docs-site-build.yml`): `docs_dir` is the repository's own or `docs`, `site_dir` is `.site`, and the
finished site is moved out to the staging directory afterwards. The checkout is disposable and nginx
never serves it.

## The build processes repository files, not repository code

Zensical is not MkDocs: it runs no `hooks:` and imports no Python from the checkout. A repository's
`mkdocs.yml` is data — pages, navigation, extensions, theme — and the builder refuses a non-empty
`hooks:` rather than accept a site that silently lost what the hook did.

The builder still keeps the blast radius small, because the checked-out files are untrusted input:
the whole pod runs as one unprivileged uid (65534) with every capability dropped and no root in it,
so the process parsing a repository's `mkdocs.yml` owns nothing outside the volume it writes. The
claim is a host directory, which no `fsGroup` reaches, so a one-shot init container takes it from
whatever root-owned revision wrote it and hands it over with `CHOWN` as its only capability.

The token is in that uid's environment, so a bug in the renderer could read it — accepted, because
it is a read-only fine-grained PAT over exactly the repositories the builder already downloads, and
no repository code runs: Zensical executes nothing from a checkout and a non-empty `hooks:` is
refused. The render child itself is given an allowlist, not the builder's whole environment
(`BUILD_ENV_KEYS` in `build.py`): the run's settings, `PATH` and `LANG`, plus the `HOME` and
`XDG_CACHE_HOME` that point into the disposable checkout — and nothing else, so a credential whose
name nobody thought to deny never reaches it. The same uid means a renderer bug can
still read `/proc/1/environ` and can write another repository's published site, which is the second
half of the same trade: no root anywhere in the path, at the price of one user that may touch
everything it publishes. The pod mounts no service-account token, so nothing in the
build can reach the API server. `docs_dir` is also checked against the checkout before the build, by
reading the config as YAML and refusing a value that resolves outside it; that check is a guardrail,
not the boundary, which remains which repositories are in scope.

Running `build.py` by hand as root still drops the render to `nobody` (`build_identity()`), so the
same rule holds outside the cluster.

## Change detection

Each run asks GitHub for the head of every (repository, ref) with a conditional request, so an
unchanged pair answers `304` and costs no rate-limit budget. Only a moved head is fetched (a tarball
from codeload, not a clone) and rebuilt. A daily full rebuild (`fullRebuildAge`) catches a change to
the template itself.

## Rebuilding by hand

```bash
kubectl -n docs create job --from=cronjob/docs-site-build docs-manual-1
kubectl -n docs logs job/docs-manual-1 -f
```

Cluster writes are the operator's, not an agent's: the site is not an agent's output.

## Why the route is LAN-only and behind authentik

`docs.kub.internal` carries `kube-system-lan-only@kubernetescrd` and then
`kube-system-authentik-forwardauth@kubernetescrd`, in that order. The content is private repository
documentation — paths, hostnames, the odd credential-shaped string if a repository is careless — so
it is not a public page: the LAN check refuses an off-LAN request before authentik is asked anything,
and the forward-auth gate then requires a session from the provider `docs` (blueprint
`cluster/helm/authentik/files/app-docs.yaml`, bound to `authentik Admins`).

The site is static files and has no identity of its own, so there is no native OIDC to prefer; the
middleware is the only mechanism available. The TLS router uses the cluster's default certificate
(`internal-tls` option in `kube-system`, no `secretName`, no `certResolver`), and the `web` router
redirects to it after the LAN check.

## First run and the token

The builder reads the token from Secret `github-docs-ro` key `token`, fed from `GITHUB_DOCS_READ_TOKEN`
in `~/.config/secrets/keys.env` — no GitHub UI step beyond creating that token. At the start of every
run it proves the token is read-only: GitHub reports no permission list for a fine-grained token, so it
deletes a git ref that cannot exist and requires the refusal (`403`); a token that can write answers
`422` and the run stops before anything is built. First run, rotation and rollback are in
`docs/runbooks/docs-site-first-run.md`.

## Rendering locally

```bash
helm template docs-site cluster/helm/docs-site -n docs
```

The builder can also run outside the cluster; `python3 cluster/helm/docs-site/files/build.py
--dry-run` prints the plan and writes nothing (it needs `GITHUB_TOKEN`, `SITE_ROOT` and `STATE`).

The identity, the branch bar and the catalogue page have tests that need none of that:

```bash
python3 hack/tests/test_docs_builder.py
```

They run the builder's own functions against a temporary served tree: the link and the bar are
written once, a chip falls back to the branch root when the page does not exist there, an idle pass
rewrites nothing, the catalogue keeps naming every branch after a failure, and it is written at
`/sites/` with no page left at the root. The front door has its own tests, which read the rendered
chart:

```bash
python3 hack/tests/test_docs_site_front_door.py
```

They pin the `302` to `frontPage`, the fallback to `/sites/` when that site is absent, the refusal of
a blank or escaping value, and the placeholder's move to `/sites/`.

<!-- chart-contract: readiness exempt — readiness shares liveness on /sites/ because nginx only serves static files and has no dependency that can fail while it runs -->
