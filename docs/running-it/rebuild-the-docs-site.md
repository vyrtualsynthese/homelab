# Rebuild the docs site

> **In one line.** The docs site is a render of every repository's `docs/` folder, rebuilt within a
> minute of a branch head moving; its front door is the handbook, and its catalogue at `/sites/` is
> the only place that says why a page is missing.
>
> **Use it when** a page is missing or stale, or a build has to be run by hand · **Verified**
> 2026-12-10 · **Kind:** how-to
>
> **Sources** `cluster/helm/docs-site/`, `hack/gen_docs.py`, `mkdocs.yml`

## What runs

`https://docs.kub.internal/` serves one site per repository, at `/<repo>/` — except a repository that
publishes both branches, which keeps one site per branch at `/<repo>/<ref>/`: this repository on
`develop` is `/homelab/develop/`, while `handbook` is `/handbook/`. The branch segment follows the
branches, not the pair, so a URL never names a branch when there is only one.

`/` is not a page: it answers a `302` to the handbook, the repository whose pages are true whichever
project you are reading. nginx sends a request to the chart value `frontPage` (`handbook`) when that
site is on disk, and to `/sites/` when it is not, so the front door never opens a 404. `/sites/` is
the catalogue — one card per repository, one row per branch that exists, with the verdict — and it is
the only place a failed build says what broke. It is deliberately not linked from the front door.

The builder is a CronJob in namespace `docs` running a Python script in the Zensical image. An
unprivileged nginx serves the same directory read-only on port 8080. Both are pinned to `nuc0`, where
the rendered tree sits on a `local-path` claim; a pod moved elsewhere cannot mount it.

No list is maintained in this repository or the chart. A repository joins by carrying a `docs/` folder
with a Markdown file, discovered through the GitHub API; one shipping its own `mkdocs.yml` is built
from it, with the shared theme added when the file declares none. The chart and its trust model are in
[the chart's README](../../cluster/helm/docs-site/README.md).

```mermaid
flowchart LR
    C[CronJob<br/>every minute] --> G[GitHub API<br/>branch heads]
    G -- moved --> T[Tarball from codeload]
    G -- 304 --> S[Skip the pair]
    T --> B[zensical build<br/>into staging]
    B -- ok --> W[Swap into /data/site]
    B -- fail --> K[Keep the last good site]
    W --> N[nginx serves it]
```

## When it rebuilds

It runs every minute, and cheaply: the builder asks GitHub for each branch head with a conditional
request, so an unchanged head answers `304` at no rate-limit cost. Only a moved head is fetched — a
tarball, not a clone — and rebuilt.

Only `main` and `develop` are built; feature branches, tags and worktrees are out of scope, so a page
written on a branch appears after the merge. A repository whose documentation is on one branch only is
served at `/<repo>/`; one that publishes both keeps the branch in the path, `/<repo>/<ref>/`. When
that changes, the repository's tree moves and the path it left behind is removed, so the old URL stops
answering rather than serving a page nothing links to. A repository that GitHub answers `404` for —
deleted, or renamed and re-listed under its new name — has its whole tree removed and its rows
forgotten on the run that notices, so `/<repo>/` stops answering. A repository the token merely lost
access to keeps its tree and its row. A full rebuild runs daily (`fullRebuildAge`,
86400s), which catches a change to the shared template that no head records.

The state file at `/data/state.json` is what makes the next run cheap: per pair, the head it last saw,
the last good build, the verdict and the failure count. It sits outside the served tree; a changed
`builder.revision` retries failed pairs at once.

## Rebuild it by hand

```bash
kubectl -n docs create job --from=cronjob/docs-site-build docs-manual-1
kubectl -n docs logs job/docs-manual-1 -f
```

Wait for the next minute when the change is on `develop`; a hand-run job is for proving a fix landed. A
second run needs the next number in the name, and overlapping the scheduled run is tolerated.

Cluster writes are yours: an agent's kubeconfig is read-only, so an agent cannot run this job and will
ask you. First start, token, rotation and rollback are in
[the first-run runbook](../runbooks/docs-site-first-run.md).

## Why a page is missing

The catalogue at `/sites/` answers this. Usual causes, in order:

**The ref was never built.** Branches, tags and worktrees are not on the site; only `main` and
`develop` are.

**The page is not on that ref.** The row gives the reason — `no docs/ directory`, or `no Markdown
file under docs/` — so an empty branch is not mistaken for a full one: the folder is on `develop`
and not on `main`, or it carries one with no Markdown.

**The branch has gone.** A branch deleted on GitHub leaves the catalogue and its old path stops
answering on the run that notices; only the branches that still exist have a row. A repository that
had two branches therefore moves its surviving site up one path (from `/<repo>/<ref>/` to
`/<repo>/`), on the run after the deletion, and the catalogue says `site missing — the next run
rebuilds it` in between.

**The build failed.** The row reads `build failed —` followed by the reason, and what is served behind
it is the last good site, if there was one — so the page is old, not absent.

**The page is not in the navigation.** This repository lists its nav by hand in its own `mkdocs.yml`;
an unlisted page renders at its address but no link leads to it.

**The token cannot see the repository.** The row reads `not readable by the token`, a verdict for a
repository GitHub refuses (`403`) rather than denies the existence of — a rate limit, a block. A
repository a *selected* fine-grained token cannot see is different: GitHub answers `404`, exactly as
for a deleted one, so the builder treats it as gone — its tree is removed and its row leaves the
catalogue. It is rebuilt from scratch if the repository becomes visible again. Check the token's
repository selection before blaming a deletion. A repository that answers `404` is therefore deleted,
renamed, or outside the token's reach, and all three leave the catalogue and stop answering on the
next run.

The builder accepts one `404` as a deletion and deletes on it (card #711), because neither guard
against it works: a second run sees the same `404` from a narrowed token, and an anonymous lookup says
nothing about a private repository. The signal is the run's log: every removal prints
`# forgot <repo>: GitHub answers 404, so the repository is gone`, and a run that forgets **more than
one** prints a single `# removal burst:` line naming them, which the `DocsSiteRemovalBurst` rule
matches and turns into a card. GitHub being unavailable produces neither: the repository listing fails
first and the run returns before any probe, so nothing is deleted.

## Read a failure

Start at the catalogue: a row reading `build failed —` is a finished run. The time shown next to a
built branch is the last good build, not the last attempt, and the catalogue is written at the end of
a run only, so a run that dies mid-build leaves the previous one standing.

Then the Job's log: one line per pair (`build`, `skip`, `absent`, `failed`) and a closing summary. The
diagnosis is the `# zensical exit <code>:` line; the log keeps the first 4,000 characters of the
builder's output, the catalogue row a one-line, 400-character cut taken from its start, which is where Zensical
puts `Error: …`. A failed build is kept in `/data/work/.failed/` for about fifteen minutes
(`WORK_SWEEP_SECONDS`).

`403` or `404` on every pair is the token's permissions, not the builder.

A run whose first line is `error: repository listing failed` and which exits 0 is one GitHub could not
be reached for, not a broken site: nothing is built, the previous site keeps serving, and the next
run a minute later retries. Only a listing failure with a status GitHub chose — `401` on the token,
`404` on the owner — fails the run and opens an alert card.

## Why it is gated

The route carries `lan-only` then `authentik-forwardauth`: an off-LAN request is refused before
authentik is asked anything, and a LAN request still needs a session from the `docs` provider, bound to
`authentik Admins`.

The content is the argument: private pages, paths and hostnames. Static files have no identity of their
own and no OIDC to prefer, so forward-auth is the only mechanism there is.
